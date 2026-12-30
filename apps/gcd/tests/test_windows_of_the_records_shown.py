"""The windows that a page opens are those of the records on it.

A page that shows what opens a window loads htmx, else a click there does
nothing. A sequence of a change and its credits have the ids of revisions:
their labels and "(sourced)" are plain text, because a window with that id
shows another record.
"""
import re

import polib
import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone, translation

from apps.gcd.models import (
    CreditType, Issue, IssueCredit, Publisher, Series, Story, StoryCredit,
    StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.gcd.models.publisher import (
    Brand, BrandGroup, BrandUse, IndiciaPublisher)
from apps.gcd.models.story import CREDIT_TYPES, STORY_TYPES
from apps.gcd.templatetags.credits import show_creator_credit
from apps.indexer.models import Indexer
from apps.mycomics.tests.test_modal_windows_focus import (
    opened_windows, shown_by_a_search)
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, IssueCreditRevision, IssueRevision, ReprintRevision,
    StoryCreditRevision, StoryRevision)
from apps.stddata.models import Country, Date, Language, Script

SOURCE = 'Letter of the test publisher'

# The labels of the credits of a sequence, in the order of the page.
CREDITS_IN_ITALIAN = {
    'Script': 'Sceneggiatura', 'Pencils': 'Matite', 'Inks': 'Chine',
    'Colors': 'Colori', 'Letters': 'Lettere', 'Editing': 'Redazione'}

pytestmark = pytest.mark.django_db


@pytest.fixture
def series():
    """A comics series."""
    country = Country.objects.get_or_create(
        code='xq', defaults={'name': 'Window Test Country'})[0]
    language = Language.objects.get_or_create(
        code='xwq', defaults={'name': 'Window Test Language'})[0]
    publisher = Publisher.objects.create(
        name='Window Test Publisher', country=country, year_began=1935)
    return Series.objects.create(
        name='Window Test Series', sort_name='Window Test Series',
        year_began=1935, publisher=publisher, country=country,
        language=language, is_comics_publication=True)


@pytest.fixture
def issue(series):
    """An issue of the series."""
    return Issue.objects.create(series=series, number='1', sort_code=1)


@pytest.fixture
def comic_type():
    """The type of a comic story."""
    return StoryType.objects.get_or_create(
        id=STORY_TYPES['comic story'],
        defaults={'name': 'comic story', 'sort_code': 99019})[0]


@pytest.fixture
def story(issue, comic_type):
    """A comic story of the issue."""
    return Story.objects.create(
        issue=issue, type=comic_type, sequence_number=1,
        title='Window Test Story', page_count=8)


@pytest.fixture
def creator():
    """A name of a creator."""
    script = Script.objects.get_or_create(
        pk=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    return CreatorNameDetail.objects.create(
        name='Test Person', in_script=script, is_official_name=True,
        creator=Creator.objects.create(
            gcd_official_name='Test Person', sort_name='Person, Test',
            birth_date=Date.objects.create(),
            death_date=Date.objects.create()))


def sourced(creator, credit_type):
    """The values of a credit of the creator that names its source."""
    return {
        'creator': creator,
        'credit_type': CreditType.objects.get_or_create(
            id=CREDIT_TYPES[credit_type],
            defaults={'name': credit_type,
                      'sort_code': 99000 + CREDIT_TYPES[credit_type]})[0],
        'is_sourced': True, 'sourced_by': SOURCE}


@pytest.fixture
def story_credit(story, creator):
    """A credit of the story with a source."""
    return StoryCredit.objects.create(
        story=story, **sourced(creator, 'script'))


@pytest.fixture
def italian(settings, tmp_path):
    """
    A site whose Italian message file, a compiled test copy, translates the
    texts that open a window. The name of a credit has another translation
    outside the credits, as "Editing" in the menu has.
    """
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8'}
    for english, credit in CREDITS_IN_ITALIAN.items():
        catalog.append(polib.POEntry(msgid=english, msgstr='Modifica'))
        catalog.append(polib.POEntry(
            msgid=english, msgctxt='credit', msgstr=credit))
    for english, text in (('(sourced)', '(con fonte)'), ('ISSUE', 'ALBO'),
                          ('preview', 'anteprima'), ('STORY', 'STORIA')):
        catalog.append(polib.POEntry(msgid=english, msgstr=text))
    folder = tmp_path / 'it' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def page(client, url):
    """The HTML of a page that must open."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


@pytest.fixture
def named_on(issue):
    """The brand and the indicia publisher records that the issue names."""
    publisher = issue.series.publisher
    group = BrandGroup.objects.create(
        name='Window Test Group', parent=publisher, issue_count=1)
    emblem = Brand.objects.create(name='Window Test Emblem', issue_count=1)
    emblem.group.add(group)
    issue.brand_emblem.add(emblem)
    issue.indicia_publisher = IndiciaPublisher.objects.create(
        name='Window Test Indicia', parent=publisher, issue_count=1,
        country=issue.series.country)
    issue.save()
    return {
        'brand_group': group, 'brand_emblem': emblem,
        'brand_use': BrandUse.objects.create(
            publisher=publisher, emblem=emblem),
        'indicia_publisher': issue.indicia_publisher}


@pytest.fixture
def editor(client, series):
    """An editor who is logged in and may reserve."""
    user = get_user_model().objects.create_superuser('window-test-indexer')
    Indexer.objects.create(user=user, country=series.country)
    client.force_login(user)
    return user


@pytest.fixture
def reprint(series, story_credit, creator, editor):
    """
    A link from the story to a sequence that only an open change of
    another issue has. The ids of that sequence and of its credit are not
    those of a published record.
    """
    issue = Issue.objects.create(series=series, number='2', sort_code=2)
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue'])
    IssueRevision.objects.create(
        changeset=changeset, issue=issue, series=series, number='2')
    sequence = StoryRevision.objects.create(
        id=story_credit.story_id + 1000, changeset=changeset, issue=issue,
        type=story_credit.story.type, sequence_number=1,
        title='Sequence of the change')
    StoryCreditRevision.objects.create(
        id=story_credit.id + 1000, changeset=changeset,
        story_revision=sequence, **sourced(creator, 'script'))
    return ReprintRevision.objects.create(
        changeset=changeset, origin=story_credit.story,
        target_revision=sequence)


@pytest.fixture
def new_issue(series, comic_type, creator, editor):
    """The change that adds an issue with one sequence."""
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=editor, change_type=CTYPES['issue_add'])
    revision = IssueRevision.objects.create(
        changeset=changeset, series=series, number='1')
    sequence = StoryRevision.objects.create(
        changeset=changeset, type=comic_type, sequence_number=1,
        title='Sequence of the change')
    StoryCreditRevision.objects.create(
        changeset=changeset, story_revision=sequence,
        **sourced(creator, 'script'))
    return revision


def issue_window(issue):
    """The address of the window with an issue."""
    return reverse('show_issue_modal', kwargs={'issue_id': issue.id})


def windows_of(credit):
    """The windows of a published sequence with one sourced credit."""
    return {'/story/%d/script/history/' % credit.story_id,
            reverse('credit_source', kwargs={'credit_id': credit.id})}


@pytest.mark.parametrize('display', ['list', 'grid'])
@pytest.mark.parametrize('name', [
    'brand_group', 'brand_emblem', 'brand_use', 'indicia_publisher'])
def test_issues_of_a_brand_or_indicia_publisher(
        client, issue, named_on, name, display):
    """Each view of the issues opens their previews."""
    html = page(client, '/%s/%d/?display=%s' % (
        name, named_on[name].id, display))

    assert opened_windows(html) == {issue_window(issue)}


def test_issue_changed_today(client, issue, editor):
    """Daily Changes opens the preview of a changed issue."""
    get_user_model().objects.get_or_create(username=settings.ANON_USER_NAME)
    IssueRevision.objects.create(
        issue=issue, series=issue.series, number='1',
        changeset=Changeset.objects.create(
            state=states.APPROVED, indexer=editor,
            change_type=CTYPES['issue']))

    html = page(client, reverse('changes_by_date', kwargs={
        'show_date': timezone.now().date().isoformat()}))

    assert opened_windows(html) == {issue_window(issue)}


def check_plain(html, sequence):
    """The page shows the sequence of a change with its sourced credit."""
    assert sequence.title in html
    assert 'Script:' in html
    # The button of a published credit holds the same word with no space.
    assert ' (sourced)' in html.replace('>(sourced)', '')


@pytest.mark.parametrize('address', [
    '/reprint/revision/{link}/remove/',
    '/reprint/revision/{link}/side/edit_note_target/',
    '/reprint/revision/{link}/select_internal/story/{sequence}'
    '/changeset/{changeset}/side/target/'])
def test_both_sequences_of_a_reprint_link(
        client, story_credit, reprint, address):
    """Only the published sequence of the two opens windows."""
    html = page(client, address.format(
        link=reprint.id, sequence=reprint.target_revision_id,
        changeset=reprint.changeset_id))

    assert opened_windows(html) == windows_of(story_credit)
    check_plain(html, reprint.target_revision)


def test_story_for_a_matching_sequence(client, story_credit, reprint):
    """The page that asks before it adds a matching sequence."""
    html = page(client, '/reprint/revision/%d/create_sequence/issue/%d'
                        '/story/%d/' % (reprint.id,
                                        reprint.target_revision.issue_id,
                                        story_credit.story_id))

    assert opened_windows(html) == windows_of(story_credit)


@pytest.mark.parametrize('chosen', ['one', 'several'])
def test_story_to_copy(client, story_credit, reprint, chosen):
    """The pages that ask before they copy one story, or several."""
    selection = client.get(reverse('add_story', kwargs={
        'issue_revision_id': reprint.changeset.issuerevisions.get().id,
        'changeset_id': reprint.changeset_id}),
        {'copy': '1', 'added_sequence_number': '2'})
    assert selection.status_code == 302
    session = client.session
    session['cached_stories'] = [story_credit.story_id]
    session.save()
    record = 'story_%d' % story_credit.story_id

    response = client.post(selection.url, {
        'one': {'object_choice': record, 'select_object': 'select'},
        'several': {'cached_objects': [record],
                    'copy_selected_cached_objects': 'story'}}[chosen],
        follow=True)

    assert response.status_code == 200
    html = response.content.decode()
    assert story_credit.story.title in html
    assert opened_windows(html) == windows_of(story_credit)


@pytest.mark.parametrize('address', [
    '/story/revision/{sequence}/remove/',
    '/issue/revision/{issue}/copy_story_revision/{changeset}'
    '?copied_sequence_number=1'])
def test_sequence_that_only_the_change_has(client, reprint, address):
    """The pages that remove or copy a sequence of a change open none."""
    sequence = reprint.target_revision

    html = page(client, address.format(
        sequence=sequence.id, changeset=reprint.changeset_id,
        issue=reprint.changeset.issuerevisions.get().id))

    assert opened_windows(html) == set()
    check_plain(html, sequence)


def test_preview_of_a_changed_issue(client, reprint):
    """Only "Editing:" opens a window: the history of the issue itself."""
    revision = reprint.changeset.issuerevisions.get()

    html = page(client, reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': revision.id}))

    assert opened_windows(html) == {
        '/issue/%d/editing/history/' % revision.issue_id}
    check_plain(html, reprint.target_revision)


def test_preview_of_a_new_issue(client, new_issue):
    """An issue that is not published has no history: no window opens."""
    html = page(client, reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': new_issue.id}))

    assert opened_windows(html) == set()
    assert 'Editing:' in html
    check_plain(html, new_issue.changeset.storyrevisions.get())


@pytest.mark.parametrize('credit_type', ['script', 'editing'])
def test_first_row_of_the_history_of_a_credit(
        client, issue, story, creator, editor, credit_type):
    """The first row shows the credit of a revision: "(sourced)" is text."""
    change = {'changeset': Changeset.objects.create(
        state=states.APPROVED, indexer=editor, change_type=CTYPES['issue'])}
    if credit_type == 'script':
        StoryCreditRevision.objects.create(
            story_revision=StoryRevision.objects.create(
                story=story, issue=issue, type=story.type,
                sequence_number=1, **change),
            **change, **sourced(creator, credit_type))
        address = '/story/%d/script/history/' % story.id
    else:
        IssueCreditRevision.objects.create(
            issue_revision=IssueRevision.objects.create(
                issue=issue, series=issue.series, number='1', **change),
            **change, **sourced(creator, credit_type))
        address = '/issue/%d/editing/history/' % issue.id

    html = page(client, address)

    assert 'Test Person</a> (sourced)' in html
    assert opened_windows(html) == set()


def test_credits_of_an_export_open_no_window(story, story_credit):
    """The API and the exports take the credits as text without markup."""
    assert show_creator_credit(story, 'script', url=False) == (
        'Test Person (sourced)')


def test_issue_page_in_italian(client, italian, issue, story_credit, creator):
    """
    The buttons that open the windows are in Italian. "Editing" is the word
    of the credit, never the one of the menu.
    """
    IssueCredit.objects.create(issue=issue, **sourced(creator, 'editing'))

    html = page(client, '/issue/%d/?lang=it' % issue.id)

    assert html.count('>Redazione:</button>') == 1
    assert 'Modifica:' not in html
    assert html.count('>(con fonte)</button>') == 2
    assert '(sourced)' not in html


def test_preview_of_a_new_issue_in_italian(client, italian, new_issue):
    """The plain texts of a change are in Italian, as the buttons are."""
    html = page(client, reverse('preview_revision', kwargs={
        'model_name': 'issue', 'id': new_issue.id}) + '?lang=it')

    assert 'Redazione:' in html
    assert 'Sceneggiatura:' in html
    assert 'Script:' not in html
    assert 'Modifica:' not in html
    assert 'Test Person</a> (con fonte)' in html
    assert '(sourced)' not in html


@pytest.mark.parametrize('address, before', [
    ('/issue/{issue}/', ['Redazione']), ('/story/{story}/modal/', [])])
def test_credits_of_a_sequence_in_italian(
        client, italian, story, creator, address, before):
    """
    Each label opens the history of its own credit and is in Italian, with
    the word of the credit. The issue page has the one of the issue first.
    """
    for name in CREDITS_IN_ITALIAN:
        StoryCredit.objects.create(
            story=story, **sourced(creator, name.lower()))

    html = page(client, address.format(
        issue=story.issue_id, story=story.id) + '?lang=it')

    assert re.findall(r'"beforeend">([^<]*):</button>', html) == (
        before + list(CREDITS_IN_ITALIAN.values()))
    assert re.findall(r'/story/%d/(.*)/history/' % story.id, html) == [
        name.lower() for name in CREDITS_IN_ITALIAN]


def check_previews_in_italian(html, icons):
    """The page has the icons, with their title and text in Italian."""
    assert html.count('/preview-search.svg') == icons
    assert html.count('alt="anteprima"') == icons
    assert html.count('title="anteprima"') >= icons
    assert '"preview"' not in html


@pytest.mark.parametrize('address, icons', [
    ('/series/{series}/overview/', 2), ('/creator/{creator}/issues/', 1),
    ('/creator/{creator}/sequences/', 2)])
def test_previews_of_a_list_in_italian(
        client, italian, story_credit, address, icons):
    """The icons of an issue and of a sequence, one of each at most."""
    check_previews_in_italian(page(client, address.format(
        series=story_credit.story.issue.series_id,
        creator=story_credit.creator.creator_id) + '?lang=it'), icons)


def test_previews_of_a_search_in_italian(italian, story):
    """The buttons of the results, and the entry of the table."""
    with translation.override('it'):
        results, entry = shown_by_a_search(story)

    check_previews_in_italian(results, 2)
    # The title of each button besides the one of its icon.
    assert results.count('title="anteprima"') == 4
    assert '[ALBO]</button>' in results
    assert '[STORIA]</button>' in results
    check_previews_in_italian(entry, 1)


def test_plain_credit_is_english_in_every_language(
        italian, story, story_credit):
    """The search index and the exports hold the same words as in English."""
    with translation.override('it'):
        assert show_creator_credit(story, 'script', url=False) == (
            'Test Person (sourced)')
