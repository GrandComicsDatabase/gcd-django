"""
The pages of the editing queues, the editing bar above them and the page
to add new records show their texts in the language of the page when the
message file of that language translates them. The tests use their own
message files for six languages with different plural rules; Italian is
one example among them.
"""
import re
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from types import SimpleNamespace

import polib
import pytest
from django.contrib.auth.models import Permission, User
from django.template.defaultfilters import title
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import translation

from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (Changeset, ChangesetComment, CoverRevision,
                            PublisherRevision, CTYPES)


def _serbian(number):
    """The plural form of Serbian for a number: 1, 2 to 4, 5 and more."""
    if number % 10 == 1 and number % 100 != 11:
        return 0
    if 2 <= number % 10 <= 4 and not 10 <= number % 100 < 20:
        return 1
    return 2


# The languages of the test: how many plural forms each has, its rule as
# the head of a message file writes it, and the same rule as a function.
LANGUAGES = {
    'it': (2, '(n != 1)', lambda number: int(number != 1)),
    'de': (2, '(n != 1)', lambda number: int(number != 1)),
    'es': (2, '(n != 1)', lambda number: int(number != 1)),
    'fr': (2, '(n > 1)', lambda number: int(number > 1)),
    'sr': (3, '(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && '
              '(n%100<10 || n%100>=20) ? 1 : 2)', _serbian),
    'ja': (1, '0', lambda number: 0),
}
in_each_language = pytest.mark.parametrize('language', list(LANGUAGES))

# The texts with a variable part, as the message file holds them.
SENTENCES = ('%(start)s to %(end)s of %(total)s',
             'reviewed by %(approver)s')
# The number of changes of a kind of record, in the heading of its list.
COUNTED = ('(%(counter)s change)', '(%(counter)s changes)')
# The texts with a variable part as the pages of the tests show them.
FILLED = {'1 to 1 of 1', '1 to 2 of 2', '1 to 3 of 3', 'reviewed by'}
BAR = ('Help', 'Editing', 'Pending', 'Covers', 'Reviewing', 'Editor Log',
       'Approved', 'Commented', 'Add New', 'Mentoring', 'Voting',
       'go to the top', 'go to the bottom')
# The texts of each page, as its url name: whole texts between two tags,
# with {} around each part that the message file translates.
PAGES = {
    'editing': (
        'GCD :: Some Editor :: {Editing Queue}', '{Records You Are Editing}',
        '{Change}', '{Approver}', '{State}', '{Last State Change}',
        '{Expires}', '{Actions}', '{None}', '{Discard}',
        '{Retract And Edit Further}'),
    'pending': (
        'GCD :: {Changes Pending Review}', '{Changes Pending Review}',
        '{Change}', '{Indexer}', '{Approver}', '{State}',
        '{Last Activity}', '{Actions}', '{None}', '{Assign}',
        '{Assign And Mentor}', '{Retract And Edit Further}', '{Unassign}',
        '{No actions available}', '{Review is overdue}',
        '{Join Discussion}'),
    'reviewing': (
        'GCD :: Some Editor :: {Changes Under Review}',
        '{Changes Under Review}', '{Change}', '{Indexer}', '{State}',
        '{Last Activity}', '{Actions}', '{Unassign}'),
    'approved': (
        'GCD :: Some Editor :: {Approved Changes}',
        '{Approved Changes} {1 to 1 of 1}', '{Approved Changes}',
        '{Change Type}', '{Filter Changes}', '{Changeset}',
        '{Current Data}', '{Approver}', '{Last Activity}'),
    'commented': (
        'GCD :: Some Editor :: {Commented Changes}',
        '{Changes With My Comments} {1 to 1 of 1}', '{Commented Changes}',
        '{Change Type}', '{Indexer}', '{All indexers}', '{Filter Changes}',
        '{Changeset}', '{Current Data}', '{Approver}', '{Last Comment}'),
    'editor_log': (
        'GCD :: Some Editor :: {Editor Log}',
        '{Reviewed Changes} {1 to 2 of 2}', '{Editor Log}',
        '{Change Type}', '{Indexer}', '{All indexers}', '{Your mentees}',
        '{Other indexers}', '{Filter Changes}', '{Changeset}',
        '{Current Data}', '{Last Activity}'),
    'pending_covers': (
        'GCD :: {Covers Pending Review}',
        '{Covers Pending for Approval} {1 to 3 of 3}', '{reviewed by}',
        '{Assign}', '{No actions available}'),
    'mentoring': (
        'GCD :: {Mentoring New Indexers}', '{My mentees}', '{Indexer}',
        '{Country}', '{Last Login}', '{Actions}',
        '{Understands Indexing - Release as Full Indexer}',
        '{Indexer Inactive - Return to Unmentored Status}',
        '{New indexers with a mentor}', '{Mentor}'),
    'contacting': (
        'GCD :: {Contacting Indexers}',
        '{Users who have opted-in for email.}',
        "{After copying and saving into a file, you can load this into a "
        "spreadsheet by selecting 'tab' as the field delimiter.}",
        '{Indexer}', '{Country}', '{E-Mail}'),
    'add': (
        'GCD :: {Add Data Objects}', '{Add Award}', '{Add Character}',
        '{Add Creator}', '{Add Feature}', '{Add Group}', '{Add Printer}',
        '{Add Publisher}', '{Add Story Arc}', '{Add Universe}',
        '{Issues are added from the corresponding series page, series from '
        'the publisher page and brands and indicia publishers from the '
        'page of their parent publisher.}'),
}
EMPTY = {
    'editing': '{You are not editing any records.}',
    'pending': '{No changes are pending review.}',
    'reviewing': '{No changes are under your review.}',
}
ISSUE_CHANGES = {
    'issue': '{issue}',
    'issue_add': '{issue skeletons}',
    'issue_bulk': '{issue bulk changes}',
    'variant_add': '{issue variant add (with base)}',
}


def _english(text):
    """A text of a page as the English page shows it."""
    return text.replace('{', '').replace('}', '')


def _in(language, text):
    """A text of a page with the test translation of each marked part."""
    return text.replace('{', '[%s] ' % language).replace('}', '')


def _form(language, index):
    """The test translation of one plural form of the counted heading."""
    return '[%s] (%%(counter)s) form %d' % (language, index)


def _msgids():
    """The texts that the message files translate, without the counted."""
    msgids = set(BAR + SENTENCES)
    for texts in (*PAGES.values(), EMPTY.values(), ISSUE_CHANGES.values()):
        for text in texts:
            parts = text.split('{')[1:]
            msgids.update(part.split('}')[0] for part in parts)
    return msgids - FILLED


class _TextParser(HTMLParser):
    """
    Reads the texts that a reader sees on a page: the text between two
    tags, the label of a submit button, the title of an element and the
    label of a group of choices.
    """

    def __init__(self):
        """Starts outside any script or drawing, with no text read."""
        super().__init__()
        self.hidden_depth = 0
        self.texts = set()

    def handle_starttag(self, tag, attrs):
        """Keeps the label of a submit button, a title, a group label."""
        attributes = dict(attrs)
        if tag in ('script', 'style', 'svg'):
            self.hidden_depth += 1
        if tag == 'input' and attributes.get('type') == 'submit':
            self.texts.add(attributes.get('value'))
        if tag == 'optgroup':
            self.texts.add(attributes.get('label'))
        if attributes.get('title'):
            self.texts.add(attributes['title'])

    def handle_endtag(self, tag):
        """Ends a script, a style sheet or a drawing."""
        if tag in ('script', 'style', 'svg') and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data):
        """Keeps a text outside scripts, with single spaces."""
        text = ' '.join(data.split())
        if text and not self.hidden_depth:
            self.texts.add(text)


def _texts(content):
    """The texts of a page or of a part of a page."""
    page = _TextParser()
    page.feed(content)
    return page.texts


def _read(client, url_name, language=None):
    """The texts of a page, asked in a language or in English."""
    response = client.get(reverse(url_name),
                          {'lang': language} if language else {})
    assert response.status_code == 200
    return _texts(response.content.decode())


def _user(username, first_name, last_name, country, permissions=(),
          **indexer_values):
    """A user with an indexer profile and permissions of the indexer app."""
    user = User.objects.create_user(username, first_name=first_name,
                                    last_name=last_name, password=username,
                                    email='%s@example.com' % username)
    Indexer.objects.create(user=user, country=country, **indexer_values)
    for codename in permissions:
        user.user_permissions.add(Permission.objects.get(
            codename=codename, content_type__app_label='indexer'))
    return user


def _change(country, state, indexer, approver=None):
    """A change of a publisher in a state."""
    changeset = Changeset.objects.create(
        state=state, indexer=indexer, approver=approver,
        change_type=CTYPES['publisher'])
    PublisherRevision.objects.create(changeset=changeset,
                                     name='Test Publisher', country=country)
    return changeset


def _approved_by(country, indexer, editor):
    """A change of an indexer that the editor reviewed and approved."""
    changeset = _change(country, states.APPROVED, indexer, editor)
    ChangesetComment.objects.create(
        changeset=changeset, commenter=editor, text='',
        old_state=states.REVIEWING, new_state=states.APPROVED)
    return changeset


def _cover(issue, state, indexer, approver=None):
    """An uploaded cover of an issue, waiting for an editor."""
    changeset = Changeset.objects.create(
        state=state, indexer=indexer, approver=approver,
        change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=changeset, issue=issue)
    return changeset


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of every marked text; a page asked with ?lang= uses it. The language
    of the last page asked does not stay on for the next test.
    """
    for language, (forms, rule, form_of) in LANGUAGES.items():
        catalog = polib.POFile()
        catalog.metadata = {
          'Content-Type': 'text/plain; charset=UTF-8',
          'Plural-Forms': 'nplurals=%d; plural=%s;' % (forms, rule)}
        for msgid in sorted(_msgids()):
            catalog.append(polib.POEntry(msgid=msgid,
                                         msgstr=_in(language, '{' + msgid)))
        catalog.append(polib.POEntry(
          msgid=COUNTED[0], msgid_plural=COUNTED[1],
          msgstr_plural={index: _form(language, index)
                         for index in range(forms)}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


@pytest.fixture
def editor(any_country):
    """An editor who may open every queue."""
    return _user('editor', 'Some', 'Editor', any_country,
                 ('can_reserve', 'can_approve', 'can_mentor', 'can_contact'))


@pytest.fixture
def queues(editor, any_country, any_added_issue):
    """
    Changes in every state of the queues: of the editor, of an indexer, of
    a new indexer without a mentor, and changes that the editor or another
    editor reviews; two mentees, one of them of the editor, who approved a
    change of each of an indexer and of the mentee; three uploaded covers.
    """
    other_editor = _user('other.editor', 'Other', 'Editor', any_country,
                         ('can_reserve', 'can_approve'))
    indexer = _user('some.indexer', 'Some', 'Indexer', any_country,
                    opt_in_email=True)
    new_indexer = _user('new.indexer', 'New', 'Indexer', any_country,
                        is_new=True)
    mentee = _user('some.mentee', 'Some', 'Mentee', any_country,
                   is_new=True, mentor=editor)
    _user('other.mentee', 'Other', 'Mentee', any_country, is_new=True,
          mentor=other_editor)

    _change(any_country, states.OPEN, editor)
    _change(any_country, states.PENDING, editor)
    _change(any_country, states.PENDING, indexer)
    _change(any_country, states.PENDING, new_indexer)
    _change(any_country, states.REVIEWING, indexer, editor)
    _change(any_country, states.REVIEWING, indexer, other_editor)
    overdue = _change(any_country, states.REVIEWING, indexer, other_editor)
    Changeset.objects.filter(id=overdue.id).update(
        modified=datetime.now(timezone.utc) - timedelta(weeks=2))
    _change(any_country, states.DISCUSSED, indexer, other_editor)

    approved = _change(any_country, states.APPROVED, editor, other_editor)
    ChangesetComment.objects.create(
        changeset=approved, commenter=editor, text='A test comment.',
        old_state=states.OPEN, new_state=states.PENDING)
    _approved_by(any_country, indexer, editor)
    _approved_by(any_country, mentee, editor)

    _cover(any_added_issue, states.PENDING, indexer)
    _cover(any_added_issue, states.PENDING, editor)
    _cover(any_added_issue, states.REVIEWING, indexer, other_editor)


@pytest.mark.django_db
@pytest.mark.parametrize('url_name', sorted(PAGES))
def test_page_in_each_language(client, catalogs, editor, queues, url_name):
    """Each page shows its texts and the editing bar in each language."""
    client.force_login(editor)

    for language in LANGUAGES:
        texts = _read(client, url_name, language)

        expected = {_in(language, text) for text in PAGES[url_name]}
        expected.update(_in(language, '{' + text) for text in BAR)
        assert (language, expected - texts) == (language, set())


@pytest.mark.django_db
@pytest.mark.parametrize('url_name', sorted(PAGES))
def test_english_page_keeps_its_texts(client, catalogs, editor, queues,
                                      url_name):
    """In English each page shows the same texts as before."""
    client.force_login(editor)

    texts = _read(client, url_name)

    expected = {_english(text) for text in PAGES[url_name]} | set(BAR)
    assert expected - texts == set()
    assert not [text for text in texts if '] ' in text]


@pytest.mark.django_db
@pytest.mark.parametrize('number', (1, 2, 4, 5, 11, 21, 22))
def test_count_of_changes_in_each_language(client, catalogs, editor,
                                           any_country, number):
    """
    The heading of the list of a kind of record counts its changes in the
    plural form of each language: one form in Japanese, two in French
    (where 0 and 1 share a form; a kind with no change has no list, so 0
    is never shown), three in Serbian (1 and 21, 2 to 4 and 22, 5 to 20).
    """
    indexer = _user('some.indexer', 'Some', 'Indexer', any_country)
    for _ in range(number):
        _change(any_country, states.PENDING, indexer)
    client.force_login(editor)

    for language, (forms, rule, form_of) in LANGUAGES.items():
        heading = _form(language, form_of(number)) % {'counter': number}
        assert 'Publishers ' + heading in _read(client, 'pending', language)
    english = '(%d change%s)' % (number, '' if number == 1 else 's')
    assert 'Publishers ' + english in _read(client, 'pending')


@pytest.mark.django_db
@pytest.mark.parametrize('url_name', sorted(EMPTY))
def test_empty_queue_in_each_language(client, catalogs, editor, url_name):
    """A queue with no change says so in each language."""
    client.force_login(editor)

    for language in LANGUAGES:
        assert _in(language, EMPTY[url_name]) in _read(client, url_name,
                                                       language)
    assert _english(EMPTY[url_name]) in _read(client, url_name)


@pytest.mark.parametrize('change_type', sorted(ISSUE_CHANGES))
@in_each_language
def test_issue_change_of_a_log_in_each_language(catalogs, change_type,
                                                language):
    """The kind of an issue change in a list of changes is translated."""
    moment = datetime(2026, 8, 12, tzinfo=timezone.utc)
    issue = SimpleNamespace(source=SimpleNamespace(
        get_absolute_url='/issue/1/'))
    changeset = SimpleNamespace(
        id=123, inline=False, change_type=CTYPES[change_type],
        changeset_action='', issuerevisions=SimpleNamespace(all=[issue]),
        indexer=SimpleNamespace(indexer=None),
        approver=SimpleNamespace(indexer=None), last_remark=moment)
    context = {'items': [changeset], 'CTYPES': CTYPES}

    with translation.override(language):
        translated = _texts(render_to_string(
            'oi/bits/activity_queues.html', context))
    with translation.override('en'):
        english = _texts(render_to_string(
            'oi/bits/activity_queues.html', context))

    assert _in(language, ISSUE_CHANGES[change_type]) in translated
    assert _english(ISSUE_CHANGES[change_type]) in english


# The texts that the queue pages, the page to add new records and the
# change history of a record built from words of their own, as the
# message file holds them. The kinds of change name the choices of the
# change type filter, with their context of the message file.
SEARCH = ('Search:', 'Begin Typing To Search...', 'Searching...')
HISTORY = ('Date Approved', 'Indexer', 'Approver', 'Changed Fields')
DELETED = ('This %(description)s has been deleted.  The most recent change '
           'in its history should include a comment explaining the '
           'deletion.')
KIND_CONTEXT = 'change type'
KINDS = tuple(kind for kind in CTYPES if kind != 'unknown')


@pytest.fixture
def word_catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of the search box texts, of the history headings, of the headings of
    the queue lists (the plain form of their counted part keeps the
    English heading readable) and of the kinds of change, these with
    their context. A page asked with ?lang= uses it.
    """
    for language, (forms, rule, form_of) in LANGUAGES.items():
        catalog = polib.POFile()
        catalog.metadata = {
          'Content-Type': 'text/plain; charset=UTF-8',
          'Plural-Forms': 'nplurals=%d; plural=%s;' % (forms, rule)}
        for msgid in sorted(set(SEARCH + HISTORY + QUEUE_LISTS +
                                (DELETED,))):
            catalog.append(polib.POEntry(msgid=msgid,
                                         msgstr=_in(language, '{' + msgid)))
        for kind in KINDS:
            catalog.append(polib.POEntry(msgctxt=KIND_CONTEXT, msgid=kind,
                                         msgstr=_in(language, '{' + kind)))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


# The heading of each list of the queues, in the order of the pages.
QUEUE_LISTS = (
    'Awards', 'Creators', 'Creator Signatures', 'Publishers',
    'Indicia / Colophon Publishers', 'Brand Groups', 'Brand Emblems',
    'Brand Uses', 'Printers', 'Indicia Printers', 'Series', 'Features',
    'Feature Logos', 'Story Arcs', 'Universes', 'Characters', 'Groups',
    'Issue Skeletons', 'Issue Bulk Changes', 'Issues', 'Received Awards',
    'Creator Art Influences', 'Creator Degrees', 'Creator Memberships',
    'Creator Non Comic Works', 'Creator Relations', 'Creator Schools',
    'Series Bonds', 'Feature Relations', 'Story Arc Relations',
    'Character Relations', 'Group Relations', 'Group Memberships',
    'Covers', 'Images')


class _ChoiceParser(HTMLParser):
    """Reads the choices of the change type filter of a page."""

    def __init__(self):
        """Starts outside the filter, with no choice read."""
        super().__init__()
        self.inside = False
        self.choice = False
        self.choices = set()

    def handle_starttag(self, tag, attrs):
        """Enters the filter, or one of its choices."""
        if tag == 'select' and dict(attrs).get('name') == 'change_type':
            self.inside = True
        self.choice = self.inside and tag == 'option'

    def handle_endtag(self, tag):
        """Leaves the filter or a choice."""
        if tag == 'select':
            self.inside = False
        self.choice = False

    def handle_data(self, data):
        """Keeps the label of a choice, with single spaces."""
        if self.choice and data.strip():
            self.choices.add(' '.join(data.split()))


def _choices(client, url_name, language=None):
    """The labels of the change type filter of a page."""
    response = client.get(reverse(url_name),
                          {'lang': language} if language else {})
    assert response.status_code == 200
    page = _ChoiceParser()
    page.feed(response.content.decode())
    return page.choices


@pytest.mark.django_db
@pytest.mark.parametrize('url_name', ('approved', 'commented',
                                      'editor_log'))
def test_change_types_in_each_language(client, word_catalogs, editor,
                                       queues, url_name):
    """
    The filter of the lists of reviewed changes names each kind of change
    in the language of the page; in English the names stay as before.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        expected = {_in(language, '{' + kind) for kind in KINDS}
        assert (language, expected - _choices(client, url_name, language)) \
            == (language, set())
    assert set(KINDS) - _choices(client, url_name) == set()


def _kinds_of_rows(client, url_name, language=None):
    """The kind of change that each row of a list names in its first
    column: the text of its link to the change."""
    response = client.get(reverse(url_name),
                          {'lang': language} if language else {})
    assert response.status_code == 200
    link = re.escape(reverse('compare', kwargs={'id': 1})).replace(
        '1', r'\d+')
    return set(re.findall(r'href="%s">([^<]+)</a>' % link,
                          response.content.decode()))


@pytest.mark.django_db
@pytest.mark.parametrize('url_name', ('approved', 'commented',
                                      'editor_log'))
def test_kind_of_each_row_in_each_language(client, word_catalogs, editor,
                                           queues, url_name):
    """
    Each row of the lists of reviewed changes names the kind of its
    change, here a publisher, with the same name as the filter above,
    in the language of the page; in English the name stays as before.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        assert (language, _kinds_of_rows(client, url_name, language)) \
            == (language, {_in(language, '{publisher')})
    assert _kinds_of_rows(client, url_name) == {'publisher'}


@pytest.mark.django_db
def test_search_box_in_each_language(client, word_catalogs, editor):
    """
    The search box beside each kind of record on the page to add new
    records shows its label, its hint and its waiting text in the
    language of the page; in English they stay as before.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        response = client.get(reverse('add'), {'lang': language})
        content = response.content.decode()
        texts = _texts(content)
        assert _in(language, '{Search:') in texts
        assert _in(language, '{Searching...') in texts
        assert 'placeholder="%s"' % _in(
            language, '{Begin Typing To Search...') in content
    content = client.get(reverse('add')).content.decode()
    assert {'Search:', 'Searching...'} - _texts(content) == set()
    assert 'placeholder="Begin Typing To Search..."' in content


@pytest.mark.django_db
def test_queue_list_headings_in_each_language(client, word_catalogs,
                                              editor, queues):
    """
    The pending queue heads each list with the kind of record in the
    language of the page, in the list and in the links above it; in
    English the headings stay as before. Every list of the queues has
    its heading in each language.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        response = client.get(reverse('pending'), {'lang': language})
        texts = _texts(response.content.decode())
        for heading in ('Publishers', 'Covers'):
            name = _in(language, '{%s (' % heading)
            assert any(text.startswith(name) and ' change' in text
                       for text in texts), (language, heading)
            assert any(text.startswith(name) and ' change' not in text
                       for text in texts), (language, heading)
        titles = [str(section['title']) for section in
                  response.context['data']]
        assert titles == [_in(language, '{' + name) for name in QUEUE_LISTS]
    texts = _texts(client.get(reverse('pending')).content.decode())
    for heading in ('Publishers', 'Covers'):
        assert any(text.startswith(heading + ' (') and ' change' in text
                   for text in texts), heading
        assert any(text.startswith(heading + ' (') and ' change' not in
                   text for text in texts), heading


@pytest.mark.django_db
def test_change_history_headings_in_each_language(client, word_catalogs,
                                                  any_added_publisher):
    """
    The table of the change history of a record heads its columns in the
    language of the page; in English the headings stay as before.
    """
    url = reverse('change_history', kwargs={
        'model_name': 'publisher', 'id': any_added_publisher.id})

    for language in LANGUAGES:
        response = client.get(url, {'lang': language})
        assert response.status_code == 200
        texts = _texts(response.content.decode())
        expected = {_in(language, '{' + text) for text in HISTORY}
        assert (language, expected - texts) == (language, set())
    texts = _texts(client.get(url).content.decode())
    assert set(HISTORY) - texts == set()


@pytest.mark.django_db
def test_deleted_record_note_in_each_language(client, word_catalogs,
                                              any_added_publisher):
    """
    The change history of a deleted record says above its table, in the
    language of the page, that the record was deleted; in English the
    note stays as before.
    """
    any_added_publisher.deleted = True
    any_added_publisher.save()
    url = reverse('change_history', kwargs={
        'model_name': 'publisher', 'id': any_added_publisher.id})
    note = ' '.join((DELETED % {'description': 'Publisher'}).split())

    for language in LANGUAGES:
        texts = _texts(client.get(url, {'lang': language}).content.decode())
        assert ('[%s] ' % language) + note in texts, language
    assert note in _texts(client.get(url).content.decode())


# The texts of the column of changed fields for a change that added or
# deleted a record, around the kind of the record.
ADDED_DELETED = ('%(kind)s added', '%(kind)s deleted')


@pytest.fixture
def history_catalogs(word_catalogs, settings):
    """
    The message file of each language of word_catalogs also translates
    the texts of a change that added or deleted a record.
    """
    folder = settings.LOCALE_PATHS[0]
    for language in LANGUAGES:
        path = '%s/%s/LC_MESSAGES/django.mo' % (folder, language)
        catalog = polib.mofile(path)
        for msgid in ADDED_DELETED:
            catalog.append(polib.MOEntry(msgid=msgid,
                                         msgstr=_in(language, '{' + msgid)))
        catalog.save(path)
    yield


def _deleted_by_a_change(publisher):
    """An approved change of the indexer that added publisher, which
    deletes it."""
    added = publisher.revisions.get().changeset
    changeset = Changeset.objects.create(indexer=added.indexer,
                                         state=states.APPROVED,
                                         change_type=CTYPES['publisher'])
    revision = PublisherRevision.clone(data_object=publisher,
                                       changeset=changeset)
    revision.deleted = True
    revision.save()


@pytest.mark.django_db
def test_added_and_deleted_record_in_each_language(client, history_catalogs,
                                                   any_added_publisher):
    """
    The column of changed fields of the change history says that a change
    added or deleted the record, in the language of the page, with the
    kind of the record named as the lists of changes name it and with
    capitals as in English; in English the texts stay as before.
    """
    _deleted_by_a_change(any_added_publisher)
    url = reverse('change_history', kwargs={
        'model_name': 'publisher', 'id': any_added_publisher.id})

    for language in LANGUAGES:
        texts = _texts(client.get(url, {'lang': language}).content.decode())
        kind = title(_in(language, '{publisher'))
        expected = {_in(language, '{' + text) % {'kind': kind}
                    for text in ADDED_DELETED}
        assert (language, expected - texts) == (language, set())
    texts = _texts(client.get(url).content.decode())
    assert {'Publisher added', 'Publisher deleted'} - texts == set()


# The names of the states of a change in the State column of the queues,
# with their context of the message file, and the tags that the pending
# covers show over each cover.
STATE_CONTEXT = 'change state'
STATES = ('Pending Review', 'Under Review', 'In Discussion')
COVER_TAGS = ('[DELETED]', '[REPLACEMENT]', '[SUGGESTED REPLACEMENT]',
              '[VARIANT]', '[ADDITIONAL]', '[ADDED]', '[VARIANT + BASE]')


@pytest.fixture
def state_catalogs(catalogs, settings):
    """
    The message file of each language of catalogs also translates the
    names of the states of a change, with their context, and the tags of
    the pending covers and of the changes of the queues.
    """
    folder = settings.LOCALE_PATHS[0]
    for language in LANGUAGES:
        path = '%s/%s/LC_MESSAGES/django.mo' % (folder, language)
        catalog = polib.mofile(path)
        for name in states.DISPLAY_NAME.values():
            catalog.append(polib.MOEntry(msgctxt=STATE_CONTEXT,
                                         msgid=str(name),
                                         msgstr=_in(language, '{%s' % name)))
        for tag in COVER_TAGS:
            catalog.append(polib.MOEntry(msgid=tag,
                                         msgstr=_in(language, '{' + tag)))
        catalog.save(path)
    yield


@pytest.mark.django_db
def test_state_of_each_change_in_each_language(client, state_catalogs,
                                               editor, queues):
    """
    The State column of the pending queue names the state of each change
    in the language of the page; in English the names stay as before.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        expected = {_in(language, '{' + name) for name in STATES}
        assert (language, expected - _read(client, 'pending', language)) \
            == (language, set())
    assert set(STATES) - _read(client, 'pending') == set()


@pytest.mark.django_db
def test_tag_of_each_cover_in_each_language(client, state_catalogs, editor,
                                            queues):
    """
    The pending covers tag each uploaded cover, here a cover added to an
    issue without covers, in the language of the page; in English the tag
    stays as before.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        texts = _read(client, 'pending_covers', language)
        assert _in(language, '{[ADDED]') in texts, language
    assert '[ADDED]' in _read(client, 'pending_covers')


@pytest.mark.django_db
def test_tag_of_each_change_in_each_language(client, state_catalogs, editor,
                                             queues):
    """
    The pending queue tags the name of a change that adds a record, here
    a publisher, in the language of the page; in English the tag stays
    as before.
    """
    client.force_login(editor)

    for language in LANGUAGES:
        texts = _read(client, 'pending', language)
        assert _in(language, '{[ADDED]') in texts, language
    assert '[ADDED]' in _read(client, 'pending')
