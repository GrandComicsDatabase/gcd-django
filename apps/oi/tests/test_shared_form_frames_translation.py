"""
The frames that all editing forms share show their texts in the language
of the page when the message file of that language translates them: the
frames that add a record, change a record, change issues in bulk and
confirm a deletion, the rows of a formset, the scans above a form and the
link to the story of a reprint, and the page that confirms the discard of
a change. The tests use their own message files for six languages;
Italian is one example among them. The texts that change
with a number have their plural forms, which differ in French, Serbian
and Japanese.
"""
import io
from types import SimpleNamespace

import polib
import pytest
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.test import override_settings
from django.urls import reverse
from django.utils import translation
from django.utils.html import escapejs
from PIL import Image as pyImage

from apps.gcd.models import Image, ImageType, Issue
from apps.indexer.models import Indexer
from apps.gcd.templatetags.display import show_story_short
from apps.oi import states
from apps.oi.models import (CTYPES, AwardRevision, Changeset,
                            ChangesetComment, IssueRevision, RevisionLock)
from apps.oi.templatetags.editing import (
    adding_alternative, adding_button, adding_heading, adding_title,
    link_other_reprint, scan_label)
from apps.oi.tests.test_shared_forms_translation import (
    LANGUAGES, _content, _get, _in, _not_on_page, _post, _received_award_url,
    award, back_to_english, indexer_client)

# The plural forms of each language, as the message file gives them.
PLURAL_FORMS = {
    'it': 'nplurals=2; plural=(n != 1);',
    'de': 'nplurals=2; plural=(n != 1);',
    'fr': 'nplurals=2; plural=(n > 1);',
    'es': 'nplurals=2; plural=(n != 1);',
    'sr': 'nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
          'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);',
    'ja': 'nplurals=1; plural=0;',
}
# The texts of the frames.
CANCEL = 'Cancel'
ADD_ANOTHER, REMOVE_ABOVE = 'Add Another', 'Remove Above'
ADDING_AWARD, SUBMIT_AWARD = 'Adding Award', 'Submit New Award'
ADDING_RECEIVED = 'Adding the Award: %(award)s for %(kind)s: %(recipient)s'
ADDING_RECEIVED_TITLE = 'Adding'
SUBMIT_RECEIVED = 'Submit new received award'
ISSUE = 'Issue'
ADDING_PUBLISHER, SUBMIT_PUBLISHER = 'Adding Publisher', 'Submit New Publisher'
ADDING_ISSUE = 'Adding Issue to %(series)s'
ADDING_ISSUE_TITLE = 'Adding Issue'
SUBMIT_ISSUE = 'Submit New Issue'
COPY_ISSUE = 'Submit New Issue And Copy From Predecessor'
EDIT_BOTH = 'Save New Variant Issue For *%(issue)s* And Edit Both'
ADDING_CREATOR, SUBMIT_CREATOR = 'Adding Creator', 'Submit New Creator'
COMPARE = 'Compare Changes'
DISCUSS = 'Discuss'
DISCARD = 'Discard All Changes'
INDICIA_SCAN = 'Indicia Scan'
NEW_WINDOW = 'Open in a new window'
REVISION_BUTTONS = ('Save And Continue Editing',
                    'Save And Return To Changeset',
                    'Return To Changeset Without Saving')
MIGRATE = 'Save And Migrate Credits'
DELETION_TITLE = 'Confirm deletion of %(object)s'
DELETION_QUESTION = 'Are you sure you want to delete %(object)s?'
DELETION_REASON = 'Please explain the reason for deletion (required):'
CONFIRM_DELETION = 'Confirm Deletion'
CHANGING_ISSUES = 'Changing Issues'
BULK_NOTE = ('Note that only fields which are currently the same for all '
             'issues can be changed.')
BULK_SUBMIT = 'Submit bulk change Issues'
REPRINT_OF = '%(story)s <br> of %(issue)s'
ADDING_STORY, SAVE_STORY = 'Adding Story', 'Save Story'
DISCARD_TITLE = 'Confirm discard of %(changeset)s'
DISCARD_QUESTION = ('Are you sure you want to discard the change for '
                    '%(changeset)s?')
CONFIRM = 'Confirm'
# The names of the records that the views of apps/oi/views.py give to the
# page that adds a record.
RECORDS = (
    'Publisher', 'Indicia / Colophon Publisher', 'Brand Group',
    'Brand Emblem', 'Printer', 'Indicia Printer', 'Series', 'Issue',
    'Issues', 'Variant Issue', 'Story', 'Feature', 'Feature Logo',
    'Relation with Feature', 'StoryArc', 'Relation with Story Arc',
    'Universe', 'Character', 'Relation with Character', 'Group',
    'Relation with Group', 'Group Membership for a Character',
    'Group Member', 'Award', 'Award of a Creator', 'Creator',
    'Signature of a Creator', 'Relation with Creator',
    'School of a Creator', 'School Degree of a Creator',
    'Membership of a Creator', 'Art Influence of a Creator',
    'Non Comic Work of a Creator')
BRAND_USE = 'BrandUse for %(brand)s at %(publisher)s'
ADDING_ISSUES = 'Adding Issues to %(series)s'
ADDING_VARIANT = 'Adding Variant Issue of %(issue)s'
ADDING_VARIANT_BOTH = 'Adding Variant Issue of %(issue)s and edit both'
AWARD_HOLDERS = ('Story', 'Issue', 'Series')
SAVE_VARIANT = 'Save New Variant Issue'
OWNERSHIP_SCAN = 'Statement of Ownership Scan'
ADD_PAGE_TEXTS = (
    ADDING_ISSUES, ADDING_VARIANT, ADDING_VARIANT_BOTH, SAVE_VARIANT,
    OWNERSHIP_SCAN) + AWARD_HOLDERS + tuple(
    text % name for name in RECORDS + (BRAND_USE,)
    for text in ('Adding %s', 'Submit New %s'))
# The texts that change with a number, as (singular, plural).
MATCH = ('%(count)s issue matches the search criteria.',
         '%(count)s issues match the search criteria.')
UNRESERVED = ('Only %(count)s of these issues is currently unreserved and '
              'will be part of this bulk change.',
              'Only %(count)s of these issues are currently unreserved and '
              'will be part of this bulk change.')
RESERVED = ('The following %(count)s issue is currently reserved by other '
            'indexers and will not be part of the change:',
            'The following %(count)s issues are currently reserved by other '
            'indexers and will not be part of the change:')
PLURALS = (MATCH, UNRESERVED, RESERVED)
TEXTS = (
    CANCEL, ADD_ANOTHER, REMOVE_ABOVE, ADDING_AWARD, SUBMIT_AWARD,
    ADDING_RECEIVED, ADDING_RECEIVED_TITLE, SUBMIT_RECEIVED, ISSUE,
    ADDING_PUBLISHER, SUBMIT_PUBLISHER, ADDING_ISSUE, ADDING_ISSUE_TITLE,
    SUBMIT_ISSUE, COPY_ISSUE, EDIT_BOTH, ADDING_CREATOR, SUBMIT_CREATOR,
    COMPARE, DISCUSS, DISCARD, INDICIA_SCAN, NEW_WINDOW, MIGRATE,
    DELETION_TITLE, DELETION_QUESTION,
    DELETION_REASON, CONFIRM_DELETION, CHANGING_ISSUES, BULK_NOTE,
    BULK_SUBMIT, REPRINT_OF, DISCARD_TITLE, DISCARD_QUESTION,
    CONFIRM, ADDING_STORY, SAVE_STORY) + REVISION_BUTTONS + ADD_PAGE_TEXTS


def _plural(language, texts, form):
    """Return the test translation of one plural form of a text."""
    return '[%s %d] %s' % (language, form, texts[min(form, 1)])


def _form_of(language, count):
    """Return the number of the plural form of a count in a language."""
    if language == 'ja':
        return 0
    if language == 'fr':
        return int(count > 1)
    if language == 'sr':
        if count % 10 == 1 and count % 100 != 11:
            return 0
        if 2 <= count % 10 <= 4 and not 10 <= count % 100 < 20:
            return 1
        return 2
    return int(count != 1)


@pytest.fixture
def languages(settings, tmp_path):
    """
    The message file of each language of the test holds a test
    translation of each text of the frames, and each plural form of the
    texts with a number.
    """
    for language in LANGUAGES:
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': PLURAL_FORMS[language]}
        for text in sorted(set(TEXTS)):
            catalog.append(polib.POEntry(msgid=text,
                                         msgstr=_in(language, text)))
        forms_count = int(PLURAL_FORMS[language].split(';')[0][-1])
        for singular, plural in PLURALS:
            catalog.append(polib.POEntry(
              msgid=singular, msgid_plural=plural,
              msgstr_plural={form: _plural(language, (singular, plural),
                                           form)
                             for form in range(forms_count)}))
        folder = tmp_path / language / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _title(page):
    """Return the text of the tab of a page."""
    return page.split('<title>', 1)[1].split('</title>', 1)[0].strip()


def _button(page, name):
    """Return the label of the button of a page with that name."""
    button = page.split('name="%s"' % name, 1)[1]
    return button.split('>', 1)[1].split('</button>', 1)[0].strip()


@pytest.fixture
def media_root(tmp_path):
    """Store the scans of the test in a folder of its own."""
    with override_settings(MEDIA_ROOT=f'{tmp_path}/media/'):
        yield tmp_path


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_award_pages(indexer_client, languages, award, any_added_issue,
                     language):
    """
    The pages that add an award and a received award show the title, the
    heading and the buttons of the frame in the language, and in English
    the same texts as before.
    """
    show = (lambda text: _in(language, text)) if language else str
    page = _content(_get(indexer_client, reverse('add_award'), language))
    assert _not_on_page(page, [show(text) for text in (
      ADDING_AWARD, SUBMIT_AWARD, CANCEL)]) == []

    page = _content(_get(indexer_client,
                         _received_award_url(award, any_added_issue),
                         language))
    assert show(ADDING_RECEIVED) % {
      'award': award, 'kind': show(ISSUE),
      'recipient': any_added_issue} in page
    title = page.split('<title>', 1)[1].split('</title>', 1)[0]
    assert title.strip() == show(ADDING_RECEIVED_TITLE)
    assert _not_on_page(page, [show(text) for text in (
      SUBMIT_RECEIVED, CANCEL)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_publisher_page(indexer_client, languages, language):
    """
    The page that adds a publisher shows the title and the buttons of the
    frame in the language.
    """
    show = (lambda text: _in(language, text)) if language else str
    page = _content(_get(indexer_client, reverse('add_publisher'),
                         language))

    assert _not_on_page(page, [show(text) for text in (
      ADDING_PUBLISHER, SUBMIT_PUBLISHER, CANCEL)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_add_issue_page(indexer_client, languages, any_added_series,
                        language):
    """
    The page that adds an issue names the series in a sentence of the
    language, has its title in the language, and shows the buttons and
    the title label in it.
    """
    show = (lambda text: _in(language, text)) if language else str
    url = reverse('add_issue', kwargs={'series_id': any_added_series.id})
    page = _content(_get(indexer_client, url, language))

    assert show(ADDING_ISSUE) % {'series': any_added_series} in page
    title = page.split('<title>', 1)[1].split('</title>', 1)[0]
    assert title.strip() == show(ADDING_ISSUE_TITLE)
    assert _not_on_page(page, [show(text) for text in (
      SUBMIT_ISSUE, COPY_ISSUE, CANCEL)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_add_variant_page_button(indexer_client, languages, any_added_issue,
                                 language):
    """
    The page that adds a variant shows the button that also opens the base
    issue in the language, with the name of that issue in it.
    """
    show = (lambda text: _in(language, text)) if language else str
    page = _content(_get(indexer_client, reverse('add_variant_issue', kwargs={
      'issue_id': any_added_issue.id}), language))

    button = page.split('name="edit_with_base"', 1)[1]
    label = button.split('>', 1)[1].split('</button>', 1)[0]
    assert label.strip() == show(EDIT_BOTH) % {'issue': any_added_issue}


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_add_creator_page(indexer_client, languages, language):
    """
    The page that adds a creator shows its frame and the rows of external
    links in the language.
    """
    show = (lambda text: _in(language, text)) if language else str
    page = _content(_get(indexer_client, reverse('add_creator'), language))

    assert _not_on_page(page, [show(text) for text in (
      ADDING_CREATOR, SUBMIT_CREATOR, CANCEL)]) == []
    assert "addText: '%s'" % escapejs(show(ADD_ANOTHER)) in page
    assert "deleteText: '%s'" % escapejs(show(REMOVE_ABOVE)) in page


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_add_sequence_page(indexer_client, languages, any_edit_story_rev,
                           language):
    """
    The page that adds a sequence to an issue shows its title, its heading
    and its two buttons in the language, and in English the same texts as
    before.
    """
    show = (lambda text: _in(language, text)) if language else str
    changeset = any_edit_story_rev.changeset
    query = {'added_sequence_number': any_edit_story_rev.sequence_number + 1}
    if language:
        query['lang'] = language
    response = indexer_client.get(reverse('add_story', kwargs={
      'issue_revision_id': changeset.issuerevisions.get().id,
      'changeset_id': changeset.id}), query)
    assert response.status_code == 200
    page = _content(response)

    assert _title(page) == show(ADDING_STORY)
    assert '<h1>%s</h1>' % show(ADDING_STORY) in page
    assert _button(page, 'add') == show(SAVE_STORY)
    assert _button(page, 'cancel_return') == show(CANCEL)


def _texts_of_add_pages(show):
    """
    Return, for each page that adds a record, the texts that the page
    shows and the texts that it must show, by the kind of text and the
    values that the view gives. show gives a text in the language of the
    page.
    """
    texts = {}
    for name in RECORDS:
        texts['title', name] = (adding_title(name), show('Adding ' + name))
        texts['heading', name] = (adding_heading(name, ''),
                                  show('Adding ' + name))
        for label in ('Submit new', 'Submit New'):
            texts['button', label, name] = (adding_button(label, name),
                                            show('Submit New ' + name))
    use = {'brand': 'Test Emblem', 'publisher': 'Test Publisher'}
    name = BRAND_USE % use
    texts['title', name] = (adding_title(name),
                            show('Adding ' + BRAND_USE) % use)
    texts['button', name] = (adding_button('Submit new', name),
                             show('Submit New ' + BRAND_USE) % use)
    texts['title', None] = (adding_title(None), show(ADDING_RECEIVED_TITLE))

    for name, info, text, values in (
            ('Issue', 'to X', ADDING_ISSUE, {'series': 'X'}),
            ('Issues', 'to X', ADDING_ISSUES, {'series': 'X'}),
            ('Variant Issue', 'of X', ADDING_VARIANT, {'issue': 'X'}),
            ('Variant Issue', 'of X and edit both', ADDING_VARIANT_BOTH,
             {'issue': 'X'})):
        texts['heading', name, info] = (adding_heading(name, info),
                                        show(text) % values)
    for kind in AWARD_HOLDERS:
        info = 'the Award: Test Award for %s: X' % kind
        texts['heading', info] = (
          adding_heading(None, info), show(ADDING_RECEIVED) % {
            'award': 'Test Award', 'kind': show(kind), 'recipient': 'X'})

    for label, name, text in (
            ('Save New', 'Variant Issue', SAVE_VARIANT),
            ('Save', 'Story', SAVE_STORY),
            ('Submit new received award', '', SUBMIT_RECEIVED),
            ('Submit bulk change', 'Issues', BULK_SUBMIT)):
        texts['button', label, name] = (adding_button(label, name),
                                        show(text))
    texts['second button', 'copy'] = (adding_alternative(COPY_ISSUE),
                                      show(COPY_ISSUE))
    texts['second button', 'both'] = (
      adding_alternative(EDIT_BOTH % {'issue': 'X'}),
      show(EDIT_BOTH) % {'issue': 'X'})
    for label in (INDICIA_SCAN, OWNERSHIP_SCAN):
        texts['scan', label] = (scan_label(label), show(label))
    return texts


@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_texts_of_each_add_page(languages, language):
    """
    Each page that adds a record shows its title, its heading and its
    buttons in the language, with the name of its record, and in English
    "Adding" and "Submit New" with that name; the two scans of an issue
    show their labels in the language.
    """
    show = (lambda text: _in(language, text)) if language else str

    with translation.override(language or 'en'):
        wrong = {key: (str(shown), expected) for key, (shown, expected)
                 in _texts_of_add_pages(show).items()
                 if str(shown) != expected}

    assert wrong == {}


def _award_change(indexer, award):
    """
    Return a change of the award by the indexer, sent back once by an
    approver, so that its page shows every button and link.
    """
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['award'],
      approver=indexer)
    AwardRevision.clone(data_object=award, changeset=changeset)
    for state in (states.PENDING, states.OPEN):
        ChangesetComment.objects.create(
          commenter=indexer, text='checked', changeset=changeset,
          old_state=states.OPEN, new_state=state)
    return changeset


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_change_page_buttons(indexer_client, languages, any_indexer, award,
                             language):
    """The page of a change shows its link and buttons in the language."""
    show = (lambda text: _in(language, text)) if language else str
    changeset = _award_change(any_indexer, award)
    page = _content(_get(indexer_client,
                         reverse('edit', kwargs={'id': changeset.id}),
                         language))

    assert _not_on_page(page, [show(text) for text in (
      COMPARE, DISCUSS, DISCARD)]) == []


def _add_scan(issue):
    """Give the issue an indicia scan."""
    image = Image.objects.create(
      content_type=ContentType.objects.get_for_model(issue),
      object_id=issue.id, type=ImageType.objects.get(name='IndiciaScan'))
    data = io.BytesIO()
    pyImage.new('RGB', (60, 90), 'white').save(data, 'PNG')
    image.image_file.save('scan.png', ContentFile(data.getvalue()))
    return image


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_revision_page(indexer_client, languages, any_editing_changeset,
                       any_edit_story_rev, media_root, language):
    """
    The page that changes an issue shows the label of its scan, the link
    to the scan and the buttons in the language; the page of a sequence
    with old credits shows the button that migrates them.
    """
    show = (lambda text: _in(language, text)) if language else str
    _add_scan(any_edit_story_rev.story.issue)
    any_editing_changeset.change_type = CTYPES['issue']
    any_editing_changeset.save()
    revision = IssueRevision.objects.get(changeset=any_editing_changeset)
    page = _content(_get(indexer_client, reverse('edit_revision', kwargs={
      'model_name': 'issue', 'id': revision.id}), language))

    assert '<summary>%s</summary>' % show(INDICIA_SCAN) in page
    assert 'alt="%s"' % show(INDICIA_SCAN) in page
    assert _not_on_page(page, [show(text) for text in (
      (NEW_WINDOW,) + REVISION_BUTTONS)]) == []

    any_edit_story_rev.script = 'Some Writer'
    any_edit_story_rev.save()
    page = _content(_get(indexer_client, reverse('edit_revision', kwargs={
      'model_name': 'story', 'id': any_edit_story_rev.id}), language))
    assert show(MIGRATE) in page


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_deletion_page(indexer_client, languages, award, language):
    """
    The page that asks the reason of a deletion shows its texts in the
    language, also when it comes back without a reason.
    """
    show = (lambda text: _in(language, text)) if language else str
    url = reverse('delete_revision', kwargs={'model_name': 'award',
                                             'id': award.id})
    for response in (_get(indexer_client, url, language),
                     _post(indexer_client, url, {'comments': ' '},
                           language)):
        page = _content(response)
        assert show(DELETION_TITLE) % {'object': award} in page
        assert show(DELETION_QUESTION) % {'object': award} in page
        assert _not_on_page(page, [show(text) for text in (
          DELETION_REASON, CONFIRM_DELETION, CANCEL)]) == []


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
def test_confirm_discard_page(indexer_client, languages, any_indexer, award,
                              language):
    """
    The page that asks the indexer to confirm the discard of a change, which
    the Discard All Changes button opens, shows its title, its question and
    its buttons in the language, and in English the same texts as before.
    """
    show = (lambda text: _in(language, text)) if language else str
    changeset = _award_change(any_indexer, award)
    page = _content(_get(indexer_client, reverse('confirm_discard', kwargs={
      'id': changeset.id, 'has_comment': 1}), language))

    assert _not_on_page(page, [
      show(DISCARD_TITLE) % {'changeset': changeset},
      show(DISCARD_QUESTION) % {'changeset': changeset},
      show(CONFIRM), show(CANCEL)]) == []


def _bulk_page(client, series, language=None):
    """Return the page that changes in bulk the issues of a series."""
    query = {'target': 'issue', 'method': 'icontains', 'logic': 'False',
             'series': series.name, 'order1': 'series'}
    if language:
        query['lang'] = language
    response = client.get(reverse('edit_issues_in_bulk'), query)
    assert response.status_code == 200
    return _content(response)


def _more_issues(issue, count):
    """Add issues to the series of the issue, up to count issues."""
    for number in range(2, count + 1):
        Issue.objects.create(number=str(number), series=issue.series,
                             sort_code=issue.sort_code + number)


def _reserve(issue, country):
    """Reserve the issue for a change of another indexer."""
    other = User.objects.create_user('other', password='other')
    Indexer.objects.create(user=other, country=country)
    changeset = Changeset.objects.create(
      indexer=other, state=states.OPEN, change_type=CTYPES['issue'])
    RevisionLock.objects.create(
      content_type=ContentType.objects.get_for_model(issue),
      object_id=issue.id, changeset=changeset)


@pytest.mark.django_db
@pytest.mark.parametrize('count', (1, 2, 5, 21))
def test_bulk_page_in_each_language(indexer_client, languages,
                                    any_added_issue, any_country, count):
    """
    The page that changes issues in bulk counts the issues, the
    unreserved issues and the reserved issues with the plural form of
    each language, and shows its other texts in the language, the title
    of its tab and its heading too.
    """
    _more_issues(any_added_issue, count + 1)
    _reserve(any_added_issue, any_country)
    for language in LANGUAGES:
        page = _bulk_page(indexer_client, any_added_issue.series, language)
        found = {}
        for texts, number in ((MATCH, count + 1), (UNRESERVED, count),
                              (RESERVED, 1)):
            found[texts[0]] = _plural(
              language, texts, _form_of(language, number)) % {
                'count': number} in page
        assert found == {texts[0]: True for texts in PLURALS}
        assert _not_on_page(page, [_in(language, text) for text in (
          CHANGING_ISSUES, BULK_NOTE, BULK_SUBMIT, CANCEL)]) == []
        assert _title(page) == _in(language, CHANGING_ISSUES)
        assert '<h1>%s</h1>' % _in(language, CHANGING_ISSUES) in page


@pytest.mark.django_db
@pytest.mark.parametrize(('count', 'match'), (
    (1, '1 issue matches the search criteria.'),
    (3, '3 issues match the search criteria.')))
def test_bulk_page_in_english(indexer_client, languages, any_added_issue,
                              any_country, count, match):
    """
    In English the page that changes issues in bulk shows the same texts
    as before, with the singular for one issue.
    """
    _more_issues(any_added_issue, count)
    page = _bulk_page(indexer_client, any_added_issue.series)
    assert _not_on_page(page, (match, CHANGING_ISSUES, BULK_NOTE,
                               BULK_SUBMIT, CANCEL)) == []
    assert _title(page) == CHANGING_ISSUES
    assert '<h1>%s</h1>' % CHANGING_ISSUES in page

    if count > 1:
        # With its only issue reserved, the series has no issue to change
        # and the page sends the user to the error page, as before.
        _reserve(any_added_issue, any_country)
        page = _bulk_page(indexer_client, any_added_issue.series)
        unreserved = count - 1
        assert UNRESERVED[unreserved != 1] % {'count': unreserved} in page


@pytest.mark.django_db
@pytest.mark.parametrize('language', (None,) + LANGUAGES)
@pytest.mark.parametrize('side', ('target', 'origin'))
def test_reprint_link(languages, any_added_story, side, language):
    """
    The link to the story of a reprint, its target or its origin, joins the
    story and its issue with a sentence of the language.
    """
    show = (lambda text: _in(language, text)) if language else str
    reprint = SimpleNamespace(**{side: any_added_story})

    with translation.override(language or 'en'):
        story = link_other_reprint(reprint, side == 'target')
        story_link = '<a href="%s">%s</a>' % (
          any_added_story.get_absolute_url(),
          show_story_short(any_added_story))

    assert story == show(REPRINT_OF) % {
      'story': story_link, 'issue': any_added_story.issue.full_name()}
