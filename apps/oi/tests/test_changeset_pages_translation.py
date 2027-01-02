"""
The changeset pages of a change (the page of an open change of an issue,
of a new variant and of two issues with their buttons and forms, the page
of a change in each state of the review, the table of the comments and the
title line of a change of two issues and of a brand use) show their texts
in the language of the page when the message file of that language
translates them. Six languages stand for all: Italian, German, Spanish,
French, Serbian and Japanese.
"""
import re
from html.parser import HTMLParser

import polib
import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import translation

from apps.indexer.models import Indexer
from apps.oi import states
from apps.gcd.models import StoryType
from apps.oi.models import (BrandUseRevision, Changeset, ChangesetComment,
                            IssueRevision, PublisherRevision, StoryRevision,
                            CTYPES)
from apps.oi.templatetags.editing import header_link
from apps.oi.tests.test_moved_sequence_reprints import (
    _add_issue, _add_story, _reserve_two_issues)

# The languages of the test.
LANGUAGES = ('it', 'de', 'es', 'fr', 'sr', 'ja')
in_each_language = pytest.mark.parametrize('language', LANGUAGES)

# The texts as their msgids, by the part of the page that shows them.
FORM = (
  'Comments:',
  'Information about the changes submitted. Will not be displayed, but is '
  'stored in the change history. Note that emojis are currently not '
  'supported.',
  'Discard All Changes', 'Add Comment', 'Compare Changes')
COMMENTS = ('Commenter', 'Comment', 'Revision', 'Timestamp', 'Old State',
            'New State')
PENDING = (
  'This change has been submitted for approval, but is not yet under '
  'review.', 'Retract And Edit Further')
REVIEWING = (
  'This change has been submitted for approval, and is being reviewed by '
  'GCD editor %(editor)s.',)
APPROVED = (
  'This change has been approved. If you would like to make further '
  'changes, please reserve the record again.',)
DISCARDED = (
  'This change has been discarded. This means that the changes have '
  '<strong>not</strong> been applied to the original record. If you would '
  'like to make changes, please reserve the record again.',)
EDITED_BY = ('This change is being edited by %(indexer)s.',)
ANY_ISSUE = (
  'Add Sequence', 'Edit Issue Fields', 'Move To Series With ID',
  'Enter the id of the series from its url: www.comics.org/series/#id',
  'brand/indicia publisher values might reset', 'Preview')
SEQUENCES = ('Edit', 'Compare & Copy', 'Mark To Delete', 'Migrate Credits')
ONE_ISSUE = (
  'Add Variant Issue', 'Edit Issue & Sequence Reprint Links', 'Add Reprint',
  'Copy Sequence', 'Select file:',
  'Import Sequences (TSV)', 'Import Sequences (CSV)',
  'Import Sequences (JSON)', 'Import Sequences (YAML)')
ISSUE = ('Migrate Editing', 'Reorder Issue Sequences', 'Remove New Sequence',
         'number of sequence to copy')
NO_SEQUENCES = (
  'Compare With & Copy From Preceding Issue', 'Import Issue (TSV)',
  'Import Issue (CSV)', 'Import Issue (JSON)', 'Import Issue (YAML)',
  '<a class="new_window" href="%(url)s" target="_blank">Information</a> '
  'about the file format for imports.')
VARIANT = (
  '(variant of %(base_issue)s)', 'Remove New Variant',
  'Compare With & Copy From Preceding Issue',
  'Compare With & Copy From Base Issue',
  'A cover sequence can be added in case the cover artwork is different '
  'between variant and base.',
  'Changes between variant and base besides the cover are so far not '
  'supported, while some changes can be captured in the notes.',
  'Copy Cover Sequence', 'Copy Sequence', '(Variant)')
TWO_ISSUES = ('Compare With & Copy From Preceding Issue',
              'Move To Other Issue', 'No stories for this issue/variant.')
# An open change that an editor sent back: a sequence marked to delete.
RETURNED = ('Discuss', 'Restore')
# The title line of a change of a brand use.
BRAND_USE = ('%(emblem)s at %(publisher)s (%(year)s)',)
TEXTS = set(FORM + COMMENTS + PENDING + REVIEWING + APPROVED + DISCARDED +
            EDITED_BY + ANY_ISSUE + SEQUENCES + ONE_ISSUE + ISSUE +
            NO_SEQUENCES + VARIANT + TWO_ISSUES + RETURNED + BRAND_USE)
# The text of the title line of a change of two issues.
TWO_TITLES = '%(first)s and %(second)s'

# The pages of the tests and the texts that each one shows.
PAGES = {
  'open issue': FORM + COMMENTS + ANY_ISSUE + SEQUENCES + ONE_ISSUE + ISSUE,
  'open issue without sequences': (FORM + COMMENTS + ANY_ISSUE + ONE_ISSUE +
                                   NO_SEQUENCES),
  'open variant': FORM + COMMENTS + ANY_ISSUE + VARIANT,
  'open two issues': FORM + COMMENTS + ANY_ISSUE + SEQUENCES + TWO_ISSUES,
  'open issue sent back by an editor': FORM + COMMENTS + RETURNED,
  'open brand use': BRAND_USE,
  'pending': PENDING,
  'reviewing': REVIEWING,
  'approved': APPROVED,
  'discarded': DISCARDED,
  'edited by another': EDITED_BY,
}


def _in(language, text):
    """
    The test translation of a text in the message file of a language: the
    text between the code of the language and its end mark, so that one
    text is never found inside another.
    """
    return '[%s] %s [/%s]' % (language, text, language)


def _visible(text):
    """A text as a reader sees it: no tags, single spaces."""
    return ' '.join(re.sub(r'<[^>]+>', '', text).split())


def _found(text, page):
    """
    Whether a page shows a text, whatever values the page puts in the
    places of the text that take a value (%(name)s, %s).
    """
    parts = re.split(r'%\([a-z_]+\)[sd]|%[sd]',
                     _visible(text.replace('%%', '%')))
    pattern = r'.*?'.join(re.escape(part) for part in parts)
    return re.search(pattern, page) is not None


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


def _read_page(content):
    """The texts of a page as one line with single spaces."""
    page = _PageText()
    page.feed(content)
    return ' '.join(''.join(page.pieces).split())


def _read(client, address, language=None):
    """The texts of a page, asked in a language or, with none, in English."""
    if language:
        address += '?lang=%s' % language
    response = client.get(address)
    assert response.status_code == 200
    return _read_page(response.content.decode())


def _marked(text):
    """The codes of the languages whose test translations a text shows."""
    return [code for code in LANGUAGES if '[/%s]' % code in text]


def _user(username, country, permissions=()):
    """A user with an indexer profile and permissions of the indexer app."""
    user = User.objects.create_user(username, first_name='Some',
                                    last_name='Editor', password=username)
    Indexer.objects.create(user=user, country=country, max_reservations=20)
    for codename in permissions:
        user.user_permissions.add(Permission.objects.get(
            codename=codename, content_type__app_label='indexer'))
    return user


def _publisher_change(country, state, indexer, approver=None):
    """A new publisher in a change in the given state, with a comment."""
    changeset = Changeset.objects.create(
        state=state, indexer=indexer, approver=approver,
        change_type=CTYPES['publisher'])
    PublisherRevision.objects.create(changeset=changeset,
                                     name='Test Publisher', country=country)
    _comment(changeset, indexer, state)
    return changeset


def _comment(changeset, commenter, state):
    """A comment on a change."""
    ChangesetComment.objects.create(
        changeset=changeset, commenter=commenter, text='A test comment.',
        old_state=states.OPEN, new_state=state)


def _edit(changeset):
    """The address of the changeset page of a change."""
    return reverse('edit', kwargs={'id': changeset.id})


@pytest.fixture
def catalogs(settings, tmp_path):
    """
    Each language of the test has a message file with a test translation
    of every marked text of the changeset pages; a page asked with ?lang=
    uses it. The language of the last page asked does not stay on for the
    next test.
    """
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
        for text in sorted(TEXTS | {TWO_TITLES}):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]
    yield
    translation.deactivate()


@pytest.fixture
def indexer(any_indexer):
    """The indexer of the changes, who may also review changes."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    return any_indexer


@pytest.fixture
def pages(client, indexer, any_country, any_edit_story_rev,
          brand_use_add_values):
    """
    The addresses of the pages of the tests, by name, with the indexer
    logged in: an open change of an issue with sequences, a new sequence
    and a comment, an open change of the fields of an issue alone, an open
    change of a new variant, an open change of two issues, an open change
    of an issue that an editor sent back with a sequence marked to delete,
    an open change of a brand use, a
    change of a publisher in each later state of the review and an open
    change of another indexer.
    """
    client.force_login(indexer)
    editor = _user('some_editor', any_country, ('can_reserve',
                                                'can_approve'))
    issue_change = any_edit_story_rev.changeset
    issue_change.change_type = CTYPES['issue']
    issue_change.save()
    _comment(issue_change, indexer, states.OPEN)
    issue = issue_change.issuerevisions.get().issue
    addresses = {'open issue': _edit(issue_change)}

    issues = [issue]
    for number in ('43', '44', '45', '46'):
        issues.append(_add_issue(issues[-1], indexer, number))
    _add_story(issues[1], indexer, 0, 'First Story')
    StoryRevision.objects.create(
        changeset=issue_change, issue=issue, sequence_number=9,
        title='New Story', type=StoryType.objects.get(name='comic story'),
        feature='Test Feature', page_count=1, no_script=True,
        no_pencils=True, no_inks=True, no_colors=True, no_letters=True,
        no_editing=True)
    for sequence_number in (0, 1):
        _add_story(issues[4], indexer, sequence_number, 'Some Story')
    empty_change = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, change_type=CTYPES['issue'])
    # A change of the issue fields alone: no sequence in the change.
    IssueRevision.clone(data_object=issues[4], changeset=empty_change)
    addresses['open issue without sequences'] = _edit(empty_change)

    variant_change = Changeset.objects.create(
        state=states.OPEN, indexer=indexer,
        change_type=CTYPES['variant_add'])
    # The newest revision is the variant, the other one its base issue.
    IssueRevision.clone(data_object=issues[3], changeset=variant_change)
    IssueRevision.objects.create(
        changeset=variant_change, series=issues[3].series,
        variant_of=issues[3], variant_name='Second Cover',
        number=issues[3].number,
        indicia_publisher=issues[3].indicia_publisher, no_title=True,
        no_volume=True, no_isbn=True, no_barcode=True, no_rating=True,
        no_brand=True, no_indicia_frequency=True, page_count=32)
    addresses['open variant'] = _edit(variant_change)

    two_issues = _reserve_two_issues(client, {'issue_a': issues[1],
                                              'issue_b': issues[2]})
    addresses['open two issues'] = _edit(two_issues)

    issues.append(_add_issue(issues[-1], indexer, '47'))
    story_to_delete = _add_story(issues[5], indexer, 0, 'Story To Delete')
    returned_change = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, approver=editor,
        change_type=CTYPES['issue'])
    IssueRevision.clone(data_object=issues[5], changeset=returned_change)
    StoryRevision.clone(data_object=story_to_delete,
                        changeset=returned_change).toggle_deleted()
    addresses['open issue sent back by an editor'] = _edit(returned_change)

    brand_use_change = Changeset.objects.create(
        state=states.OPEN, indexer=indexer, change_type=CTYPES['brand_use'])
    BrandUseRevision.objects.create(changeset=brand_use_change,
                                    **brand_use_add_values)
    addresses['open brand use'] = _edit(brand_use_change)

    for name, state, approver in (
            ('pending', states.PENDING, None),
            ('reviewing', states.REVIEWING, editor),
            ('approved', states.APPROVED, editor),
            ('discarded', states.DISCARDED, editor)):
        change = _publisher_change(any_country, state, indexer, approver)
        addresses[name] = _edit(change)
    addresses['edited by another'] = _edit(
        _publisher_change(any_country, states.OPEN, editor))
    return addresses


@in_each_language
@pytest.mark.django_db
@pytest.mark.parametrize('name', sorted(PAGES))
def test_changeset_page(client, catalogs, pages, name, language):
    """Each changeset page shows its texts in the language of the page."""
    text = _read(client, pages[name], language)

    assert [msgid for msgid in PAGES[name]
            if not _found(_in(language, msgid), text)] == []


@pytest.mark.django_db
@pytest.mark.parametrize('name', sorted(PAGES))
def test_changeset_page_in_english(client, catalogs, pages, name):
    """In English each changeset page shows the same texts as before."""
    text = _read(client, pages[name])

    assert [msgid for msgid in PAGES[name]
            if not _found(msgid, text)] == []
    assert _marked(text) == []


@in_each_language
@pytest.mark.django_db
def test_title_of_two_issues(catalogs, pages, language):
    """
    The title line of a change of two issues joins the two issues with
    the word of the language for "and".
    """
    changeset = Changeset.objects.get(change_type=CTYPES['two_issues'])

    with translation.override(language):
        title = _visible(str(header_link(changeset)))

    assert _found(_in(language, TWO_TITLES), title)


@pytest.mark.django_db
def test_title_of_two_issues_in_english(catalogs, pages):
    """In English the title line of two issues says "<issue> and <issue>"."""
    changeset = Changeset.objects.get(change_type=CTYPES['two_issues'])

    with translation.override('en'):
        title = _visible(str(header_link(changeset)))

    assert re.fullmatch(r'.+ #43 and .+ #44', title)
    assert _marked(title) == []
