"""
The texts that the change pages share show in the language of the page
when the message file of that language translates them: the names of the
states of a change, the labels of the changed fields, the "added" and
"deleted" lines of the change history, the names of the changes in the
queues and on their pages, the headings of the lists of possible
duplicates, the words of the line of a sequence with no title, no
feature or no page count, the credit labels of a new sequence, and the
lines of the Tracking block of the series page, which name a bond. Six
languages stand for all: Italian, German, Spanish, French, Serbian and
Japanese. The English texts stay the same as before. The mails to the
indexers and the comments that the site stores stay in English, whatever
the language of the editor who sends them.
"""
import re
from datetime import timedelta
from html.parser import HTMLParser
from types import SimpleNamespace

import polib
import pytest
from django.apps import apps
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.template.defaultfilters import title
from django.urls import reverse
from django.utils import timezone, translation

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             ImageType, Issue, Publisher, Series,
                             SeriesBond, SeriesBondType, StoryType)
from apps.gcd.models.story import CREDIT_TYPES, show_title
from apps.gcd.templatetags.display import (changed_fields,
                                           changed_story_list, field_name,
                                           show_series_tracking,
                                           show_story_short)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (BrandUseRevision, Changeset, ChangesetComment,
                            CreatorSignatureRevision, ImageRevision,
                            IssueRevision, OngoingReservation,
                            PublisherRevision, ReprintRevision, Revision,
                            SeriesBondRevision, SeriesRevision,
                            StoryCreditRevision, StoryRevision,
                            get_issue_field_list, CTYPES)
from apps.oi.tests.test_moved_sequence_reprints import (
    _add_issue, _add_story)
from apps.stddata.models import Date, Script

# The languages of the test.
LANGUAGES = ('it', 'de', 'es', 'fr', 'sr', 'ja')
in_each_language = pytest.mark.parametrize('language', LANGUAGES)

# How each language of the test chooses the plural form of a number.
PLURAL_FORMS = {
  'it': 'nplurals=2; plural=(n != 1);',
  'de': 'nplurals=2; plural=(n != 1);',
  'es': 'nplurals=2; plural=(n != 1);',
  'fr': 'nplurals=2; plural=(n > 1);',
  'sr': 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
        'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
  'ja': 'nplurals=1; plural=0;',
}
FORMS = {'it': 2, 'de': 2, 'es': 2, 'fr': 2, 'sr': 3, 'ja': 1}

# The contexts that keep a text apart from the same English words
# elsewhere: the menu entry "Editing" is not the state of a change or
# the label of the editor credit.
STATE_CONTEXT = 'change state'
LABEL_CONTEXT = 'credit'
MENU_WORD = 'Editing'
MENU_TRANSLATION = 'Editing (menu)'

# The names of the states of a change, by state.
STATE_NAMES = {
  states.UNRESERVED: 'Available',
  states.BASELINE: 'Baseline',
  states.OPEN: 'Editing',
  states.PENDING: 'Pending Review',
  states.DISCUSSED: 'In Discussion',
  states.REVIEWING: 'Under Review',
  states.APPROVED: 'Approved',
  states.DISCARDED: 'Discarded',
}

# The kinds of records whose change history lists an added or deleted
# record, by the name that their revisions give them.
KINDS = (
  'issue', 'series', 'series_bond', 'publisher', 'brand', 'brand_group',
  'indicia_publisher', 'printer', 'indicia_printer', 'story_arc',
  'feature', 'feature_logo', 'universe', 'character', 'group',
  'character_relation', 'group_relation', 'group_membership', 'award',
  'received_award', 'creator', 'creator_membership',
  'creator_art_influence', 'creator_degree', 'creator_non_comic_work',
  'creator_relation', 'creator_school', 'creator_signature')

# The texts of the lines of the sequences in the change history.
SEQUENCE_ADDED = 'Sequence added'
SEQUENCE_DELETED = 'Sequence deleted'
SEQUENCE_LINE = 'Sequence %(number)s : %(changes)s'

# The names of the changes and of the revisions.
BULK = ('%(issue)s and %(count)d other issue',
        '%(issue)s and %(count)d other issues')
UNKNOWN = 'Unknown State'
TWO_ISSUES = '%(first)s and %(second)s'
WITH_BASE = '%(issue)s and base issue'
VARIANT = '%(change)s [Variant]'
NUMBERED = 'Changeset: %(id)d'
CHANGESET = 'Changeset'
ADDED = '[ADDED]'
VARIANT_AND_BASE = '[VARIANT + BASE]'
DELETED = '[DELETED]'
ONGOING = '%(series)s reserved by %(indexer)s'
BRAND_USE = 'brand emblem %(emblem)s used by %(publisher)s.'
BRAND_USE_IN_QUEUE = '%(emblem)s at %(publisher)s (%(year)s)'
BOND = '%(origin)s continues at %(target)s'
STORY_TO_STORY = ('%(origin)s %(origin_title)s of %(origin_issue)s '
                  'reprinted in %(target)s %(target_title)s of '
                  '%(target_issue)s')
STORY_TO_ISSUE = ('%(origin)s %(origin_title)s of %(origin_issue)s '
                  'reprinted in %(target_issue)s')
ISSUE_TO_STORY = ('%(origin_issue)s reprinted in %(target)s '
                  '%(target_title)s of %(target_issue)s')
ISSUE_TO_ISSUE = '%(origin_issue)s reprinted in %(target_issue)s'
IMAGE = '%(type)s for %(object)s'
SIGNATURE = '%(creator)s signature %(name)s'

# The headings of the lists of possible duplicates on a compare page.
SAME_SERIES = 'Series with the same name at this publisher'
SAME_ISSUES = 'Issues of this series with the same number'
OTHER_SIGNATURES = 'Other signatures of this creator'


NAMES = (UNKNOWN, TWO_ISSUES, WITH_BASE, VARIANT, NUMBERED, CHANGESET,
         ADDED, VARIANT_AND_BASE, DELETED, ONGOING, BRAND_USE,
         BRAND_USE_IN_QUEUE, BOND, STORY_TO_STORY, STORY_TO_ISSUE,
         ISSUE_TO_STORY, ISSUE_TO_ISSUE, IMAGE, SIGNATURE)
HEADINGS = (SAME_SERIES, SAME_ISSUES, OTHER_SIGNATURES)

# The words of the line of a sequence that lacks a title, a feature or a
# page count.
STORY_LINE = ('no title', 'no feature', 'no page count')

# The labels of the credits of a sequence, as the removal page of a new
# sequence shows them; the label of the editor credit takes the context
# of the credit.
CREDIT_LABELS = ('Script', 'Pencils', 'Inks', 'Colors', 'Letters',
                 'Editing')

# The words of a line of the Tracking block of the series page: what the
# bond does, by the id of its bond type (numbering, subnumbering, merge,
# reboot), then the issue of the series of the page and the issue or the
# series at the other end of the bond, and the label of its notes.
TRACKING_KINDS = {1: 'numbering continues', 4: 'subnumbering continues',
                  5: 'merges', 7: 'reboots'}
MERGE_TYPE = 5
FROM_SERIES = 'from %(series)s'
IN_SERIES = 'in %(series)s'
INTO_SERIES = 'into %(series)s'
WITH_NUMBER = 'with %(number)s'
AFTER_NUMBER = 'after %(number)s'
FROM_ISSUE = 'from %(issue)s'
WITH_ISSUE = 'with %(issue)s'
INTO_ISSUE = 'into %(issue)s'
BOND_NOTE = 'Note:'
TRACKING = tuple(TRACKING_KINDS.values()) + (
    FROM_SERIES, IN_SERIES, INTO_SERIES, WITH_NUMBER, AFTER_NUMBER,
    FROM_ISSUE, WITH_ISSUE, INTO_ISSUE, BOND_NOTE)


def _beta_label(field):
    """
    The label of a field on the compare page and in the change history as
    it was before the texts took a translation: the reference of the
    English labels.
    """
    if field in ['is_current', 'is_surrogate']:
        return '%s?' % title(field.replace('is_', ''))
    elif field in ['url', 'isbn']:
        return field.upper()
    elif field == 'after':
        return 'Add Issue After'
    elif field == 'indicia_pub_not_printed':
        return 'Indicia Publisher Not Printed'
    elif field == 'title_inferred':
        return 'Unofficial Title?'
    elif field == 'cr_creator_names':
        return 'Creator Names'
    return title(field.replace('_', ' '))


def _revision_classes():
    """Every kind of revision that the site saves, at any depth."""
    found = []
    waiting = [Revision]
    while waiting:
        for kind in waiting.pop().__subclasses__():
            waiting.append(kind)
            if not kind._meta.abstract and not kind._meta.proxy:
                found.append(kind)
    return found


def _all_fields():
    """
    The fields of every kind of revision that a compare page or the change
    history can name. A revision of an issue names its fields from the
    series and the change; its whole list comes from the issue field list
    and "after". A revision names four more fields only when they changed:
    the series of a moved issue, the publisher of a moved series, and the
    variant name and cover status of a variant.
    """
    fields = set(get_issue_field_list()) | {
        'after', 'series', 'publisher', 'variant_name',
        'variant_cover_status'}
    for kind in _revision_classes():
        if kind is not IssueRevision:
            fields |= set(kind()._field_list())
    return sorted(fields)


def _added_text(kind):
    """The English line of the change history for an added record."""
    return '%s added' % title(kind.replace('_', ' '))


def _deleted_text(kind):
    """The English line of the change history for a deleted record."""
    return '%s deleted' % title(kind.replace('_', ' '))


def _in(language, text):
    """
    The test translation of a text in the message file of a language: the
    text between the code of the language and its end mark, so that one
    text is never found inside another.
    """
    return '[%s] %s [/%s]' % (language, text, language)


def _plural_in(language, form, text):
    """The test translation of a plural form of a text in a language."""
    return _in(language, '(%d) %s' % (form, text))


def _form(language, number):
    """
    The plural form that a language of the test uses for a number, as its
    Plural-Forms line says.
    """
    if language == 'ja':
        return 0
    if language == 'fr':
        return int(number > 1)
    if language == 'sr':
        if number % 10 == 1 and number % 100 != 11:
            return 0
        if 2 <= number % 10 <= 4 and not 10 <= number % 100 < 20:
            return 1
        return 2
    return int(number != 1)


def _visible(text):
    """A text as a reader sees it: no tags, single spaces."""
    return ' '.join(re.sub(r'<[^>]+>', '', str(text)).split())


def _found(text, page):
    """
    Whether a page shows a text, whatever values the page puts in the
    places of the text that take a value (%(name)s, %s).
    """
    parts = re.split(r'%\([a-z_]+\)[sd]|%[sd]',
                     _visible(text.replace('%%', '%')))
    pattern = r'.*?'.join(re.escape(part) for part in parts)
    return re.search(pattern, _visible(page)) is not None


class _PageText(HTMLParser):
    """
    Reads the texts of a page: the text between the tags, the labels of
    its submit buttons and the titles of its elements.
    """

    def __init__(self):
        """Starts with no text read."""
        super().__init__()
        self.pieces = []

    def handle_starttag(self, tag, attrs):
        """Keeps the label of a submit button and a title."""
        attributes = dict(attrs)
        if tag == 'input' and attributes.get('type') == 'submit':
            self.pieces.append(' %s ' % attributes.get('value'))
        if attributes.get('title'):
            self.pieces.append(' %s ' % attributes['title'])

    def handle_data(self, data):
        """Keeps a text."""
        self.pieces.append(data)


def _read(client, address, language=None):
    """The texts of a page, asked in a language or, with none, in English."""
    if language:
        address += '?lang=%s' % language
    response = client.get(address)
    assert response.status_code == 200
    page = _PageText()
    page.feed(response.content.decode())
    return ' '.join(''.join(page.pieces).split())


def _marked(text):
    """The codes of the languages whose test translations a text shows."""
    return [code for code in LANGUAGES if '[/%s]' % code in str(text)]


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of every text of the test; a page asked with ?lang= uses it. The
    names of the states and the label "Editing" have the same test
    translation with their context too. The language of the last page
    asked does not stay on for the next test.
    """
    texts = (set(NAMES + HEADINGS + STORY_LINE + TRACKING) |
             set(STATE_NAMES.values()) |
             {SEQUENCE_ADDED, SEQUENCE_DELETED, SEQUENCE_LINE} |
             {_added_text(kind) for kind in KINDS} |
             {_deleted_text(kind) for kind in KINDS} |
             {_beta_label(field) for field in _all_fields()})
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': PLURAL_FORMS[language]}
        for text in sorted(texts):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        catalog.append(polib.POEntry(
            msgid=BULK[0], msgid_plural=BULK[1],
            msgstr_plural={form: _plural_in(language, form, BULK[1])
                           for form in range(FORMS[language])}))
        for text in sorted(STATE_NAMES.values()):
            catalog.append(polib.POEntry(msgctxt=STATE_CONTEXT, msgid=text,
                                         msgstr=_in(language, text)))
        catalog.append(polib.POEntry(msgctxt=LABEL_CONTEXT,
                                     msgid=MENU_WORD,
                                     msgstr=_in(language, MENU_WORD)))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


@pytest.fixture
def menu_word(catalogs, settings, tmp_path):
    """
    The message files of the test give "Editing" without a context the
    translation of the menu entry, which is not the name of the state
    or the label of the field.
    """
    for language in LANGUAGES:
        path = str(tmp_path / language / 'LC_MESSAGES' / 'django.mo')
        catalog = polib.mofile(path)
        for entry in catalog:
            if entry.msgid == MENU_WORD and not entry.msgctxt:
                entry.msgstr = _in(language, MENU_TRANSLATION)
        catalog.save(path)
    settings.LOCALE_PATHS = [str(tmp_path)]


def _user(username, country, permissions=()):
    """A user with an indexer profile and permissions of the indexer app."""
    user = User.objects.create_user(username, first_name='Some',
                                    last_name=username.title(),
                                    email='%s@example.org' % username,
                                    password=username)
    Indexer.objects.create(user=user, country=country, max_reservations=20)
    for codename in permissions:
        user.user_permissions.add(Permission.objects.get(
            codename=codename, content_type__app_label='indexer'))
    return user


@pytest.fixture
def indexer(any_indexer):
    """The indexer of the changes, who may also review changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    return any_indexer


@pytest.fixture
def editor(any_country):
    """An editor who reviews the changes of the indexer."""
    return _user('some_editor', any_country, ('can_reserve', 'can_approve'))


def _comment(changeset, commenter, old_state, new_state):
    """A comment on a change."""
    ChangesetComment.objects.create(
        changeset=changeset, commenter=commenter, text='A test comment.',
        old_state=old_state, new_state=new_state)


def _issues(issue, indexer, count):
    """
    Count new issues at the end of the series of the issue, each with its
    approved change, as the bulk edit needs.
    """
    after = Issue.objects.filter(series=issue.series).order_by(
        '-sort_code').first()
    issues = []
    for number in range(count):
        after = _add_issue(after, indexer, str(100 + number))
        issues.append(after)
    return issues


def _bulk_change(indexer, issues):
    """A change of the issues together, as the bulk edit makes it."""
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer,
        change_type=CTYPES['issue_bulk'])
    for issue in issues:
        IssueRevision.clone(data_object=issue, changeset=changeset)
    return changeset


# The states of a change and the names of their states.

@in_each_language
def test_state_names(catalogs, language):
    """Each state of a change has its name in the language of the page."""
    with translation.override(language):
        names = {state: str(name)
                 for state, name in states.DISPLAY_NAME.items()}

    assert names == {state: _in(language, name)
                     for state, name in STATE_NAMES.items()}


def test_state_names_in_english(catalogs):
    """In English the states have the same names as before."""
    with translation.override('en'):
        names = {state: str(name)
                 for state, name in states.DISPLAY_NAME.items()}

    assert names == STATE_NAMES


@in_each_language
def test_state_name_is_not_the_menu_word(menu_word, language):
    """
    The state of a change being edited has its own name, not the
    translation of the menu entry "Editing".
    """
    with translation.override(language):
        menu = translation.gettext(MENU_WORD)
        name = str(states.DISPLAY_NAME[states.OPEN])

    assert menu == _in(language, MENU_TRANSLATION)
    assert name == _in(language, MENU_WORD)


@pytest.fixture
def commented_change(client, indexer, any_country):
    """
    A change of a new publisher that waits for review, with a comment for
    each step from the start, and the page of the change, with the
    indexer logged in.
    """
    client.force_login(indexer)
    changeset = Changeset.objects.create(
        state=states.PENDING, indexer=indexer,
        change_type=CTYPES['publisher'])
    PublisherRevision.objects.create(changeset=changeset,
                                     name='Test Publisher',
                                     country=any_country)
    steps = list(STATE_NAMES)
    for old_state, new_state in zip(steps, steps[1:]):
        _comment(changeset, indexer, old_state, new_state)
    return reverse('compare', kwargs={'id': changeset.id})


@in_each_language
@pytest.mark.django_db
def test_comments_table(client, catalogs, commented_change, language):
    """
    The table of the comments of a change has the names of the states
    before and after each comment in the language of the page.
    """
    text = _read(client, commented_change, language)

    assert [name for name in STATE_NAMES.values()
            if _in(language, name) not in text] == []


@pytest.mark.django_db
def test_comments_table_in_english(client, catalogs, commented_change):
    """In English the table of the comments shows the same state names."""
    text = _read(client, commented_change)

    assert [name for name in STATE_NAMES.values()
            if not _found(name, text)] == []
    assert _marked(text) == []


# The labels of the fields.

@in_each_language
@pytest.mark.django_db
def test_field_labels(catalogs, language):
    """Each field of each kind of record has its label in the language."""
    fields = _all_fields()

    with translation.override(language):
        labels = {field: field_name(field) for field in fields}

    assert {field: label for field, label in labels.items()
            if label != _in(language, _beta_label(field))} == {}


@pytest.mark.django_db
def test_field_labels_in_english(catalogs):
    """In English each field has the same label as before."""
    fields = _all_fields()

    with translation.override('en'):
        labels = {field: field_name(field) for field in fields}

    assert {field: label for field, label in labels.items()
            if label != _beta_label(field)} == {}


@in_each_language
@pytest.mark.django_db
def test_field_label_is_not_the_menu_word(menu_word, language):
    """
    The editor credit (field "editing") has its own label, not the
    translation of the menu entry "Editing".
    """
    with translation.override(language):
        label = field_name('editing')

    assert label == _in(language, MENU_WORD)


@pytest.fixture
def series_change(client, indexer, any_added_series):
    """
    The compare page of an open change of the name, the notes and the
    publisher of a series, with the indexer logged in: a series moved to
    another publisher shows the publisher among its fields.
    """
    client.force_login(indexer)
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, change_type=CTYPES['series'])
    revision = SeriesRevision.clone(data_object=any_added_series,
                                    changeset=changeset)
    revision.name = 'Another Name'
    revision.notes = 'Other notes.'
    revision.publisher = Publisher.objects.create(
        name='Other Publisher', country=any_added_series.country,
        year_began=1940)
    revision.save()
    return reverse('compare', kwargs={'id': changeset.id})


@in_each_language
@pytest.mark.django_db
def test_compare_page_labels(client, catalogs, series_change, language):
    """The compare page names the fields in the language of the page."""
    text = _read(client, series_change, language)

    assert [field for field in ('name', 'notes', 'year_began',
                                'is_current', 'publisher')
            if _in(language, _beta_label(field)) not in text] == []


# The lines of the change history.

class _Revisions:
    """
    The revisions of one kind in a change, as the change history asks
    them: each question gives the one revision of the test.
    """

    def __init__(self, revision):
        """Holds the revision of the test."""
        self.revision = revision

    def all(self):
        """All the revisions: the same question again."""
        return self

    def get(self, **conditions):
        """The revision of the test, whatever the conditions."""
        return self.revision


class _Change:
    """A change that holds one revision under the name of each kind."""

    def __init__(self, revision):
        """Holds the revision of the test."""
        self.revision = revision

    def __getattr__(self, name):
        """The revisions of any kind: the one revision of the test."""
        return _Revisions(self.revision)


def _history_line(kind, added, deleted):
    """
    The line of the change history for a record of a kind that a change
    added, deleted or changed in no field.
    """
    revision = SimpleNamespace(
        source_name=kind, added=added, deleted=deleted,
        compare_changes=lambda: None, _field_list=lambda: [], changed={})
    record = apps.get_model('gcd', kind.title().replace('_', ''))()
    return changed_fields(_Change(revision), record)


@in_each_language
@pytest.mark.parametrize('kind', KINDS)
def test_added_and_deleted(catalogs, kind, language):
    """
    The change history says in the language of the page that a record of
    each kind was added or deleted, each kind in a sentence of its own.
    """
    with translation.override(language):
        texts = (_history_line(kind, True, False),
                 _history_line(kind, False, True))

    assert texts == (_in(language, _added_text(kind)),
                     _in(language, _deleted_text(kind)))


@pytest.mark.parametrize('kind', KINDS)
def test_added_and_deleted_in_english(catalogs, kind):
    """In English the change history says it with the same words."""
    with translation.override('en'):
        texts = (_history_line(kind, True, False),
                 _history_line(kind, False, True),
                 _history_line(kind, False, False))

    assert texts == (_added_text(kind), _deleted_text(kind), '')


@pytest.fixture
def history(client, indexer, any_added_publisher):
    """
    The change history of a publisher that a change added, with the
    indexer logged in.
    """
    client.force_login(indexer)
    return reverse('change_history',
                   kwargs={'model_name': 'publisher',
                           'id': any_added_publisher.id})


@in_each_language
@pytest.mark.django_db
def test_history_page(client, catalogs, history, language):
    """The change history page says in the language that it was added."""
    text = _read(client, history, language)

    assert _in(language, 'Publisher added') in text


@pytest.mark.django_db
def test_history_page_in_english(client, catalogs, history):
    """In English the change history page says "Publisher added"."""
    text = _read(client, history)

    assert 'Publisher added' in text
    assert _marked(text) == []


@pytest.fixture
def sequence_change(indexer, any_added_issue):
    """
    A change of an issue that adds a sequence, deletes a sequence and
    changes the title of a third one.
    """
    stories = [_add_story(any_added_issue, indexer, number, 'Story %d' %
                          number) for number in (1, 2)]
    changeset = Changeset.objects.create(
        state=states.APPROVED, indexer=indexer, change_type=CTYPES['issue'])
    IssueRevision.clone(data_object=any_added_issue, changeset=changeset)
    StoryRevision.objects.create(
        changeset=changeset, issue=any_added_issue, sequence_number=3,
        title='New Story', type=StoryType.objects.get(name='comic story'),
        feature='Test Feature', page_count=1, no_script=True,
        no_pencils=True, no_inks=True, no_colors=True, no_letters=True,
        no_editing=True)
    StoryRevision.clone(data_object=stories[0],
                        changeset=changeset).toggle_deleted()
    changed = StoryRevision.clone(data_object=stories[1],
                                  changeset=changeset)
    changed.title = 'Another Title'
    changed.save()
    return changeset


@in_each_language
@pytest.mark.django_db
def test_sequence_lines(catalogs, sequence_change, language):
    """
    The change history says in the language of the page which sequences
    a change of an issue added, deleted and changed, and in which fields:
    each line whole, the words around the number of the sequence too.
    """
    with translation.override(language):
        text = changed_story_list(sequence_change)

    lines = ''.join(
        '<li>' + _in(language, SEQUENCE_LINE) % {
          'number': number, 'changes': _in(language, changes)}
        for number, changes in ((1, SEQUENCE_DELETED), (2, 'Title'),
                                (3, SEQUENCE_ADDED)))
    assert text == '<ul class="object-page-link-list">%s</ul>' % lines


@pytest.mark.django_db
def test_sequence_lines_in_english(catalogs, sequence_change):
    """In English the lines of the sequences are the same as before."""
    with translation.override('en'):
        text = changed_story_list(sequence_change)

    assert text == (
        '<ul class="object-page-link-list">'
        '<li>Sequence 1 : Sequence deleted'
        '<li>Sequence 2 : Title'
        '<li>Sequence 3 : Sequence added</ul>')


# The line of a sequence on the pages of a change of an issue.

@pytest.fixture
def bare_sequence(client, indexer, any_added_issue):
    """
    A new sequence with no title, no feature and no page count in an open
    change of an issue, with the indexer of the change logged in.
    """
    client.force_login(indexer)
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, change_type=CTYPES['issue'])
    IssueRevision.clone(data_object=any_added_issue, changeset=changeset)
    return StoryRevision.objects.create(
        changeset=changeset, issue=any_added_issue, sequence_number=3,
        type=StoryType.objects.get(name='comic story'), no_script=True,
        no_pencils=True, no_inks=True, no_colors=True, no_letters=True,
        no_editing=True)


def _sequence_pages(client, story, language=None):
    """
    The texts of the edit page and of the compare page of the change of
    a sequence, asked in a language or, with none, in English.
    """
    return [_read(client, reverse(view, kwargs={'id': story.changeset_id}),
                  language) for view in ('edit', 'compare')]


@in_each_language
@pytest.mark.django_db
def test_sequence_line(catalogs, bare_sequence, language):
    """
    The line of a sequence says in the language of the page that the
    sequence has no title, no feature and no page count: in the list of
    the sequences of a page and in the name of the sequence.
    """
    with translation.override(language):
        texts = [show_story_short(bare_sequence), str(bare_sequence)]

    assert [(text, word) for text in texts for word in STORY_LINE
            if _in(language, word) not in text] == []


@pytest.mark.django_db
def test_sequence_line_in_english(catalogs, bare_sequence):
    """In English the line of a sequence is the same as before."""
    with translation.override('en'):
        line = show_story_short(bare_sequence)
        name = str(bare_sequence)

    assert line == ('3. <span class="italic">no title</span> '
                    '(<span class="italic">no feature</span>) comic story'
                    '<span class="italic"> no page count</span>')
    assert [word for word in STORY_LINE if word not in name] == []
    assert _marked(name) == []


@in_each_language
@pytest.mark.django_db
def test_sequence_line_on_pages(client, catalogs, bare_sequence, language):
    """
    The edit page and the compare page of a change of an issue show the
    line of a new sequence in the language of the page.
    """
    texts = _sequence_pages(client, bare_sequence, language)

    assert [(page, word) for page, text in zip(('edit', 'compare'), texts)
            for word in STORY_LINE if _in(language, word) not in text] == []


@pytest.mark.django_db
def test_sequence_line_on_pages_in_english(client, catalogs, bare_sequence):
    """In English the two pages show the same line of the sequence."""
    texts = _sequence_pages(client, bare_sequence)

    assert [(page, word) for page, text in zip(('edit', 'compare'), texts)
            for word in STORY_LINE if word not in text] == []
    assert _marked(' '.join(texts)) == []


@pytest.mark.django_db
def test_removed_sequence_comments_stay_english(client, catalogs, indexer,
                                                editor, bare_sequence):
    """
    An indexer who uses the site in Italian removes two new sequences of
    a change that an editor reviewed before; the comments that the site
    stores about them name the sequences in English: the note added to
    the comment of the first sequence and the new comment about the
    second one.
    """
    changeset = bare_sequence.changeset
    changeset.approver = editor
    changeset.save()
    second = StoryRevision.objects.create(
        changeset=changeset, issue=bare_sequence.issue, sequence_number=4,
        type=bare_sequence.type, no_script=True, no_pencils=True,
        no_inks=True, no_colors=True, no_letters=True, no_editing=True)
    ChangesetComment.objects.create(
        changeset=changeset, commenter=editor, text='Check it.',
        revision=bare_sequence, old_state=states.REVIEWING,
        new_state=states.OPEN)

    answers = [client.post(reverse('remove_story_revision',
                                   kwargs={'id': story.id}) + '?lang=it',
                           {})
               for story in (bare_sequence, second)]

    assert [answer.status_code for answer in answers] == [302, 302]
    texts = list(changeset.comments.values_list('text', flat=True))
    assert len([text for text in texts if 'no title' in text]) == 2
    assert [text for text in texts if _marked(text)] == []


@pytest.fixture
def credited_sequence(bare_sequence):
    """
    The new sequence of bare_sequence, with one credit of each type for a
    creator.
    """
    script, _ = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})
    creator = Creator.objects.create(
        gcd_official_name='Some Artist', sort_name='Artist, Some',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
        name='Some Artist', sort_name='Artist, Some', creator=creator,
        is_official_name=True, in_script=script)
    for credit_type, id in CREDIT_TYPES.items():
        StoryCreditRevision.objects.create(
            changeset=bare_sequence.changeset, story_revision=bare_sequence,
            creator=name, credit_type=CreditType.objects.get_or_create(
                id=id, defaults={'name': credit_type, 'sort_code': id})[0])
        setattr(bare_sequence, 'no_%s' % credit_type, False)
    bare_sequence.save()
    return bare_sequence


def _removal_page(client, story, language=None):
    """
    The text of the page that asks to remove a new sequence, asked in a
    language or, with none, in English.
    """
    return _read(client, reverse('remove_story_revision',
                                 kwargs={'id': story.id}), language)


@in_each_language
@pytest.mark.django_db
def test_credit_labels_on_removal_page(client, catalogs, credited_sequence,
                                       language):
    """
    The page that asks to remove a new sequence shows the label of each
    credit of the sequence in the language of the page.
    """
    text = _removal_page(client, credited_sequence, language)

    assert [label for label in CREDIT_LABELS
            if '%s:' % _in(language, label) not in text] == []


@pytest.mark.django_db
def test_credit_labels_on_removal_page_in_english(client, catalogs,
                                                  credited_sequence):
    """In English the removal page shows the same credit labels."""
    text = _removal_page(client, credited_sequence)

    assert [label for label in CREDIT_LABELS
            if '%s:' % label not in text] == []
    assert _marked(text) == []


@pytest.mark.django_db
def test_removed_variant_comments_stay_english(client, catalogs, indexer,
                                               any_added_issue):
    """
    An indexer who uses the site in Italian removes a new variant with a
    new sequence that has a comment; the note that the site adds to the
    comment names the sequence in English.
    """
    client.force_login(indexer)
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer,
        change_type=CTYPES['variant_add'])
    IssueRevision.clone(data_object=any_added_issue, changeset=changeset)
    variant = IssueRevision.objects.create(
        changeset=changeset, series=any_added_issue.series,
        variant_of=any_added_issue, variant_name='Second Cover',
        number=any_added_issue.number,
        indicia_publisher=any_added_issue.indicia_publisher, no_title=True,
        no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
        no_brand=True, no_indicia_frequency=True, page_count=32)
    sequence = StoryRevision.objects.create(
        changeset=changeset, issue=None, sequence_number=0,
        type=StoryType.objects.get(name='comic story'), no_script=True,
        no_pencils=True, no_inks=True, no_colors=True, no_letters=True,
        no_editing=True)
    ChangesetComment.objects.create(
        changeset=changeset, commenter=indexer, text='On the sequence.',
        revision=sequence, old_state=states.OPEN, new_state=states.OPEN)

    answer = client.post(reverse('remove_variant_revision',
                                 kwargs={'id': variant.id}) + '?lang=it', {})

    assert answer.status_code == 302
    texts = list(changeset.comments.values_list('text', flat=True))
    assert len([text for text in texts if 'no title' in text]) == 1
    assert [text for text in texts if _marked(text)] == []


# The names of the changes and of their revisions.

@pytest.fixture
def names(indexer, any_added_issue, any_added_variant, any_added_story,
          any_added_series, brand_use_add_values, series_bond_add_values):
    """
    The things whose names the queues and the pages of the changes show,
    by name: changes of each kind and revisions that take a sentence.
    """
    # A change takes an issue that no other open change holds.
    issues = [any_added_issue] + _issues(any_added_issue, indexer, 3)
    two = Changeset.objects.create(state=states.OPEN, indexer=indexer,
                                   change_type=CTYPES['two_issues'])
    for issue in issues[1:3]:
        IssueRevision.clone(data_object=issue, changeset=two)
    with_base = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, change_type=CTYPES['two_issues'])
    # The change lists its newest revision first: here the variant.
    for issue in (any_added_issue, any_added_variant):
        IssueRevision.clone(data_object=issue, changeset=with_base)
    variant = Changeset.objects.create(state=states.OPEN, indexer=indexer,
                                       change_type=CTYPES['variant_add'])
    IssueRevision.clone(data_object=issues[3], changeset=variant)
    IssueRevision.objects.create(
        changeset=variant, series=issues[3].series, variant_of=issues[3],
        variant_name='Second Cover', number=issues[3].number,
        indicia_publisher=issues[3].indicia_publisher, no_title=True,
        no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
        no_brand=True, no_indicia_frequency=True, page_count=32)
    unknown = Changeset.objects.create(state=states.OPEN, indexer=indexer,
                                       change_type=CTYPES['issue_add'])
    # A change of no known kind is named by its number.
    numbered = Changeset.objects.create(state=states.OPEN, indexer=indexer,
                                        change_type=CTYPES['unknown'])
    added = SeriesRevision(changeset=numbered, name='Added')
    deleted = SeriesRevision(changeset=numbered, series=any_added_series,
                             name='Deleted', deleted=True)
    story = any_added_story
    issue = any_added_issue
    image_type = ImageType(name='IndiciaScan', description='indicia scan')
    return {
      'two issues': two, 'with base issue': with_base, 'variant': variant,
      'unknown': unknown, 'numbered': numbered, 'added': added,
      'deleted': deleted, 'unsaved': Changeset(change_type=CTYPES['unknown']),
      'ongoing': OngoingReservation(series=any_added_series,
                                    indexer=indexer),
      'brand use': BrandUseRevision(**brand_use_add_values),
      'series bond': SeriesBondRevision(**series_bond_add_values),
      'issue bond': SeriesBondRevision(
          origin_issue=issues[1], target_issue=issues[2],
          **series_bond_add_values),
      'data bond': SeriesBond(**series_bond_add_values),
      'story to story': ReprintRevision(origin=story, target=story),
      'story to issue': ReprintRevision(origin=story, target_issue=issue),
      'issue to story': ReprintRevision(origin_issue=issue, target=story),
      'issue to issue': ReprintRevision(origin_issue=issue,
                                        target_issue=issue, deleted=True),
      'image': ImageRevision(type=image_type, object=issue),
      'signature': CreatorSignatureRevision(
          creator=Creator(gcd_official_name='Some Creator',
                          birth_date=Date(year='1950')), name='Sig'),
    }


def _name_texts(names):
    """
    The names that the tests read, each with the sentence it takes:
    changes and revisions in the queues and on their pages.
    """
    return (
      (str(names['two issues']), TWO_ISSUES),
      (str(names['with base issue']), WITH_BASE),
      (str(names['variant']), VARIANT),
      (names['variant'].queue_descriptor(), VARIANT_AND_BASE),
      (names['unknown'].queue_name(), UNKNOWN),
      (names['unknown'].queue_descriptor(), ADDED),
      (str(names['numbered']), NUMBERED),
      (str(names['unsaved']), CHANGESET),
      (names['added'].queue_descriptor(), ADDED),
      (names['deleted'].queue_descriptor(), DELETED),
      (str(names['ongoing']), ONGOING),
      (str(names['brand use']), BRAND_USE),
      (names['brand use'].queue_name(), BRAND_USE_IN_QUEUE),
      (str(names['series bond']), BOND),
      (names['series bond'].queue_name(), BOND),
      (str(names['issue bond']), BOND),
      (str(names['data bond']), BOND),
      (str(names['story to story']), STORY_TO_STORY),
      (str(names['story to issue']), STORY_TO_ISSUE),
      (str(names['issue to story']), ISSUE_TO_STORY),
      (str(names['issue to issue']), ISSUE_TO_ISSUE),
      (str(names['issue to issue']), DELETED),
      (str(names['image']), IMAGE),
      (str(names['signature']), SIGNATURE),
    )


@in_each_language
@pytest.mark.django_db
def test_names(catalogs, names, language):
    """
    The names of the changes and of their revisions take the sentence of
    the language of the page, with the names of the records inside it.
    """
    with translation.override(language):
        texts = _name_texts(names)

    assert [(text, sentence) for text, sentence in texts
            if not _found(_in(language, sentence), text)] == []


@pytest.mark.django_db
def test_names_in_english(catalogs, names, any_added_issue,
                          any_added_variant, any_added_story,
                          any_added_series):
    """In English the names are the same as before."""
    with translation.override('en'):
        texts = [text for text, sentence in _name_texts(names)]

    issues = Issue.objects.filter(series=any_added_issue.series,
                                  variant_of=None).order_by('sort_code')
    issue = any_added_issue
    story = any_added_story
    bond = names['series bond']
    story_name = '%s %s of %s' % (story, show_title(story, True),
                                  story.issue)
    assert texts == [
      # the newest revision first
      '%s and %s' % (issues[2], issues[1]),
      '%s and base issue' % any_added_variant,
      '%s [Variant]' % names['variant'].queue_name(),
      '[VARIANT + BASE]',
      'Unknown State',
      '[ADDED]',
      'Changeset: %d' % names['numbered'].id,
      'Changeset',
      '[ADDED]',
      '[DELETED]',
      '%s reserved by %s' % (any_added_series, names['ongoing'].indexer
                             .indexer),
      'brand emblem %s used by %s.' % (names['brand use'].emblem,
                                       names['brand use'].publisher),
      '%s at %s (1970)' % (names['brand use'].emblem.name,
                           names['brand use'].publisher.name),
      '%s continues at %s' % (bond.origin, bond.target),
      '%s continues at %s' % (bond.origin, bond.target),
      '%s continues at %s' % (issues[1], issues[2]),
      '%s continues at %s' % (bond.origin, bond.target),
      '%s reprinted in %s' % (story_name, story_name),
      '%s reprinted in %s' % (story_name, issue),
      '%s reprinted in %s' % (issue, story_name),
      '%s reprinted in %s [DELETED]' % (issue, issue),
      '%s reprinted in %s [DELETED]' % (issue, issue),
      'Indicia scan for %s' % issue,
      'Some Creator (b. 1950) signature Sig',
    ]
    assert _marked(' '.join(texts)) == []


@pytest.mark.parametrize('language', ('en',) + LANGUAGES)
@pytest.mark.django_db
def test_bond_of_two_issues_names_the_issues(catalogs, indexer,
                                             any_added_issue,
                                             series_bond_add_values,
                                             language):
    """
    A bond between two issues names the issues, not only their series:
    "Star Ranger #12 continues at Cowboy Comics #13", in English and in
    the sentence of the language of the page.
    """
    origin, target = _issues(any_added_issue, indexer, 2)
    bond = SeriesBond(origin_issue=origin, target_issue=target,
                      **series_bond_add_values)
    sentence = BOND if language == 'en' else _in(language, BOND)

    with translation.override(language):
        text = str(bond)

    assert text == sentence % {'origin': origin, 'target': target}


def _series_like(series, name):
    """A new series of the same publisher, country and language."""
    return Series.objects.create(
        name=name, publisher=series.publisher, country=series.country,
        language=series.language, year_began=series.year_began)


def _bond(origin, target, type_id, notes='', **issues):
    """A bond of a type of the Tracking block between two series."""
    bond_type = SeriesBondType.objects.get_or_create(
        id=type_id, defaults={'name': 'tracking %d' % type_id,
                              'description': 'tracking %d' % type_id})[0]
    return SeriesBond.objects.create(origin=origin, target=target,
                                     bond_type=bond_type, notes=notes,
                                     **issues)


def _shown(language, text):
    """A text of the Tracking block as the page of a language shows it."""
    return text if language == 'en' else _in(language, text)


@pytest.mark.parametrize('language', ('en',) + LANGUAGES)
@pytest.mark.parametrize('type_id', sorted(TRACKING_KINDS))
@pytest.mark.django_db
def test_tracking_lines_of_series(catalogs, any_added_series, type_id,
                                  language):
    """
    A line of the Tracking block says what the bond does and names the
    series at the other end, in the language of the page, from both
    ends: "numbering continues in Cowboy Comics" on the first series,
    "merges into ..." for a merge, "numbering continues from Star
    Ranger" on the second one. In English the lines are those of beta.
    """
    origin = _series_like(any_added_series, 'Star Ranger')
    target = _series_like(any_added_series, 'Cowboy Comics')
    _bond(origin, target, type_id)
    far = INTO_SERIES if type_id == MERGE_TYPE else IN_SERIES

    with translation.override(language):
        lines = (show_series_tracking(origin), show_series_tracking(target))
        wanted = (
          '<li> %s %s' % (_shown(language, TRACKING_KINDS[type_id]),
                          _shown(language, far) % {
                            'series': target.full_name_with_link()}),
          '<li> %s %s' % (_shown(language, TRACKING_KINDS[type_id]),
                          _shown(language, FROM_SERIES) % {
                            'series': origin.full_name_with_link()}))

    assert lines == wanted


@pytest.mark.parametrize('language', ('en',) + LANGUAGES)
@pytest.mark.parametrize('type_id', (1, MERGE_TYPE))
@pytest.mark.django_db
def test_tracking_lines_of_issues(catalogs, any_added_series, type_id,
                                  language):
    """
    A bond between two issues names the issue of the series of the page
    and the issue at the other end, in the language of the page:
    "numbering continues after 12 with Cowboy Comics #13", "merges after
    12 into ...", and "numbering continues with 13 from Star Ranger #12"
    on the second series.
    """
    origin = _series_like(any_added_series, 'Star Ranger')
    target = _series_like(any_added_series, 'Cowboy Comics')
    last = Issue.objects.create(series=origin, number='12', sort_code=12)
    first = Issue.objects.create(series=target, number='13', sort_code=13)
    _bond(origin, target, type_id, origin_issue=last, target_issue=first)
    far = INTO_ISSUE if type_id == MERGE_TYPE else WITH_ISSUE
    kind = TRACKING_KINDS[type_id]

    with translation.override(language):
        lines = (show_series_tracking(origin), show_series_tracking(target))
        wanted = (
          '<li> %s %s %s' % (
            _shown(language, kind),
            _shown(language, AFTER_NUMBER) % {'number': last.display_number},
            _shown(language, far) % {'issue': first.full_name_with_link()}),
          '<li> %s %s %s' % (
            _shown(language, kind),
            _shown(language, WITH_NUMBER) % {'number': first.display_number},
            _shown(language, FROM_ISSUE) % {
              'issue': last.full_name_with_link()}))

    assert lines == wanted


@pytest.mark.parametrize('language', ('en',) + LANGUAGES)
@pytest.mark.django_db
def test_tracking_block_on_series_page(client, catalogs, any_added_series,
                                       language):
    """
    The series page shows the Tracking block in the language of the
    page: the line of the bond and the label of its notes.
    """
    origin = _series_like(any_added_series, 'Star Ranger')
    target = _series_like(any_added_series, 'Cowboy Comics')
    _bond(origin, target, 1, notes='Same numbering.')
    address = reverse('show_series', kwargs={'series_id': origin.id})
    if language != 'en':
        address += '?lang=%s' % language

    response = client.get(address)
    with translation.override(language):
        line = '<li> %s %s' % (_shown(language, TRACKING_KINDS[1]),
                               _shown(language, IN_SERIES) % {
                                 'series': target.full_name_with_link()})

    assert response.status_code == 200
    page = response.content.decode()
    assert line in page
    assert '<dt>%s</dt><dd>Same numbering.</dd>' % _shown(
        language, BOND_NOTE) in page


@pytest.fixture
def bulk_changes(indexer, any_added_issue):
    """
    Changes of many issues together, by the number of issues besides the
    first one: 1, 2, 5 and 21.
    """
    # A change takes issues that no other open change holds.
    issues = _issues(any_added_issue, indexer, 2 + 3 + 6 + 22)
    changes, start = {}, 0
    for count in (1, 2, 5, 21):
        changes[count] = _bulk_change(indexer,
                                      issues[start:start + count + 1])
        start += count + 1
    return changes


@in_each_language
@pytest.mark.django_db
def test_issues_in_bulk(catalogs, bulk_changes, language):
    """
    The name of a change of many issues counts the other issues with the
    plural form that the language uses for that number.
    """
    with translation.override(language):
        texts = {count: str(change) for count, change in
                 bulk_changes.items()}

    assert {count: text for count, text in texts.items()
            if not _found(_plural_in(language, _form(language, count),
                                     BULK[1]), text)} == {}


def _first_issue(change):
    """The issue that the name of a change of many issues names."""
    return change.issuerevisions.all()[0]


@pytest.mark.django_db
def test_issues_in_bulk_in_english(catalogs, bulk_changes):
    """
    In English the name of a change of many issues says "1 other issue"
    for one more issue and "N other issues" for more.
    """
    with translation.override('en'):
        texts = {count: str(change) for count, change in
                 bulk_changes.items()}

    first = {count: _first_issue(change)
             for count, change in bulk_changes.items()}
    assert texts == {1: '%s and 1 other issue' % first[1],
                     2: '%s and 2 other issues' % first[2],
                     5: '%s and 5 other issues' % first[5],
                     21: '%s and 21 other issues' % first[21]}


@in_each_language
@pytest.mark.django_db
def test_queue_page(client, catalogs, indexer, bulk_changes, language):
    """
    The queue of the changes of the indexer names each change and its
    state in the language of the page.
    """
    client.force_login(indexer)

    text = _read(client, reverse('editing'), language)

    assert _found(_plural_in(language, _form(language, 5), BULK[1]), text)
    assert _in(language, STATE_NAMES[states.OPEN]) in text


@in_each_language
@pytest.mark.django_db
def test_queue_state_is_not_the_menu_word(client, menu_word, indexer,
                                          bulk_changes, language):
    """
    The queue of the changes of the indexer shows the state of a change
    being edited with its own name, not with the menu entry "Editing".
    """
    client.force_login(indexer)

    text = _read(client, reverse('editing'), language)

    assert _in(language, STATE_NAMES[states.OPEN]) in text


@pytest.mark.django_db
def test_queue_page_in_english(client, catalogs, indexer, bulk_changes):
    """In English the queue names the changes and states as before."""
    client.force_login(indexer)

    text = _read(client, reverse('editing'))

    assert '%s and 5 other issues' % _first_issue(bulk_changes[5]) in text
    assert 'Editing' in text
    assert _marked(text) == []


# The headings of the possible duplicates on a compare page.

@pytest.fixture
def compared(any_added_series_rev, any_added_issue_rev):
    """
    Revisions whose compare pages list possible duplicates: a new series,
    a new issue and a new signature of a creator. The new issue needs its
    series approved, which approves the change of the series too: both
    changes go back to the queue, where the lists show.
    """
    for revision in (any_added_series_rev, any_added_issue_rev):
        Changeset.objects.filter(id=revision.changeset_id).update(
            state=states.PENDING)
        revision.changeset.refresh_from_db()
    return (any_added_series_rev, any_added_issue_rev,
            CreatorSignatureRevision(name='Sig'))


@in_each_language
@pytest.mark.django_db
def test_headings(catalogs, compared, language):
    """The lists of possible duplicates have headings in the language."""
    with translation.override(language):
        headings = [str(revision.objects_to_compare()[0])
                    for revision in compared]

    assert headings == [_in(language, heading) for heading in HEADINGS]


@pytest.mark.django_db
def test_headings_in_english(catalogs, compared):
    """In English the lists of possible duplicates have the same headings."""
    with translation.override('en'):
        headings = [str(revision.objects_to_compare()[0])
                    for revision in compared]

    assert headings == list(HEADINGS)


# The mails and the stored comments stay in English.

@pytest.fixture
def bond_change(indexer, editor, any_country, series_bond_add_values):
    """
    A change of a bond between two series, open with the indexer and
    reviewed by the editor before, with an earlier comment of an observer.
    """
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, approver=editor,
        change_type=CTYPES['series_bond'])
    SeriesBondRevision.objects.create(changeset=changeset,
                                      **series_bond_add_values)
    observer = _user('some_observer', any_country, ('can_reserve',))
    _comment(changeset, observer, states.PENDING, states.REVIEWING)
    return changeset


def _post(client, user, address, data):
    """
    The mails that a post of a user in Italian sends, with the user
    logged in.
    """
    client.force_login(user)
    sent = len(mail.outbox)
    response = client.post(address + '?lang=it', data)
    assert response.status_code in (200, 302)
    return mail.outbox[sent:]


@pytest.mark.django_db
def test_mails_stay_english(client, catalogs, indexer, editor,
                            bond_change):
    """
    An indexer and an editor who use the site in Italian walk the change
    of a bond through its review; each mail names the change in English:
    "<series> continues at <series>".
    """
    process = reverse('process', kwargs={'id': bond_change.id})
    submit = reverse('submit', kwargs={'id': bond_change.id})
    steps = (
      (indexer, submit, {'comments': 'Please look.'}),
      (editor, process, {'release': '', 'comments': 'Not now.'}),
      (editor, process, {'assign': '', 'comments': 'Now.'}),
      (editor, process, {'discuss': '', 'comments': 'Why?'}),
      (indexer, process, {'add_comment': '', 'comments': 'Because.'}),
      (editor, process, {'disapprove': '', 'comments': 'Correct it.'}),
      (indexer, submit, {'comments': 'Corrected.'}),
      (editor, process, {'approve': '', 'comments': 'Thanks.'}),
    )
    with translation.override('en'):
        name = str(bond_change)
    for user, address, data in steps:
        mails = _post(client, user, address, data)

        assert mails, data
        assert [(data, message.body) for message in mails
                if name not in message.body or _marked(message.body)] == []


@pytest.mark.django_db
def test_discard_mails_stay_english(client, catalogs, indexer, editor,
                                    bond_change):
    """
    An indexer who discards a change and an editor who discards another
    one, both in Italian, send mails that name the change in English.
    """
    with translation.override('en'):
        name = str(bond_change)
    _post(client, indexer, reverse('submit', kwargs={'id': bond_change.id}),
          {'comments': 'Look.'})
    _post(client, indexer, reverse('process', kwargs={'id': bond_change.id}),
          {'discard': '', 'comments': 'Gone.'})
    confirm = reverse('confirm_discard',
                      kwargs={'id': bond_change.id, 'has_comment': 1})
    mails = _post(client, indexer, confirm, {'discard': ''})

    other = Changeset.objects.create(
        state=states.REVIEWING, indexer=indexer, approver=editor,
        change_type=CTYPES['series_bond'])
    SeriesBondRevision.objects.create(
        changeset=other, **{key: getattr(bond_change.seriesbondrevisions
                                         .get(), key)
                            for key in ('origin', 'target', 'bond_type')})
    mails += _post(client, editor, reverse('process', kwargs={'id': other.id}),
                   {'discard': '', 'comments': 'Not a bond.'})

    assert len(mails) >= 2
    assert [message.body for message in mails
            if _marked(message.body) or name not in message.body] == []


@pytest.fixture
def reprints_to_remove(indexer, editor, any_added_story, any_added_issue):
    """
    Two new reprint links in a change that an editor reviewed before: the
    first one has a comment, the second one has none.
    """
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, approver=editor,
        change_type=CTYPES['issue'])
    IssueRevision.clone(data_object=any_added_issue, changeset=changeset)
    first, second = _issues(any_added_issue, indexer, 2)
    reprints = [ReprintRevision.objects.create(
        changeset=changeset, origin=any_added_story, target_issue=issue)
        for issue in (first, second)]
    ChangesetComment.objects.create(
        changeset=changeset, commenter=editor, text='Check it.',
        revision=reprints[0], old_state=states.REVIEWING,
        new_state=states.OPEN)
    return reprints


@pytest.mark.django_db
def test_stored_comments_stay_english(client, catalogs, indexer,
                                      reprints_to_remove):
    """
    An indexer who uses the site in Italian removes two new reprint links;
    the comments that the site stores about them name the links in
    English: the note added to the comment of the first link and the new
    comment about the second one.
    """
    changeset = reprints_to_remove[0].changeset
    client.force_login(indexer)

    answers = [client.post(reverse('remove_reprint_revision',
                                   kwargs={'id': reprint.id}) + '?lang=it',
                           {})
               for reprint in reprints_to_remove]

    assert [answer.status_code for answer in answers] == [302, 302]
    texts = list(changeset.comments.values_list('text', flat=True))
    assert len([text for text in texts if 'reprinted in' in text]) == 2
    assert [text for text in texts if _marked(text)] == []


@pytest.mark.django_db
def test_sweep_comment_stays_english(client, catalogs, monkeypatch,
                                     editor, bond_change):
    """
    A coordinator who uses the site in Italian runs the sweep of old
    reservations; the comment that the site stores on the change of a
    bond that the edit form refuses names the bond in English.
    """
    revision = bond_change.seriesbondrevisions.get()
    monkeypatch.setattr('apps.oi.views.validate_changeset_revisions',
                        lambda changeset, request: [
                          (revision, ['A test reason.'])])
    Changeset.objects.filter(id=bond_change.id).update(
        created=timezone.now() - timedelta(weeks=52))
    editor.user_permissions.add(
        Permission.objects.get(codename='change_ongoingreservation'))
    with translation.override('en'):
        name = str(revision)
    client.force_login(editor)

    response = client.get(reverse('clear_issues') + '?lang=it')

    assert response.status_code == 200
    comment = bond_change.comments.latest().text
    assert '%s: A test reason.' % name in comment
    assert _marked(comment) == []
