# -*- coding: utf-8 -*-
"""
The preview of an issue change reads the names of the creators of its
credits in a number of queries that does not grow with the credits or the
sequences (S1039, PR #1293). The credit history of a sequence shows its
credits as stored.

The credits are those that read the creator's names on these pages: a
credited credit, without credited_as, set to the only Cyrillic name of a
creator with a Latin official name, the official name of its own script,
shown to a reader of English as "<Cyrillic> [<Latin>] (credited)".

The speed rule: every request within 1 s on production, the queries of a
request few and constant in the items, never proportional to them.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from django.contrib.auth.models import Group
from django.contrib.staticfiles import finders
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Creator, CreatorNameDetail, CreditType,
                             Story, StoryCredit, StoryType)
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueCreditRevision,
                            IssueRevision, PreviewIssue,
                            StoryCreditRevision, StoryRevision)
from apps.oi.tests.test_compare_added_row import _approve
from apps.oi.tests.test_sequence_credit_queries import (CREDIT_TABLES,
                                                        _another_issue,
                                                        _reserve,
                                                        _statements)
from apps.stddata.models import Date, Script

OFFICIAL = 'Some Writer'
CYRILLIC = 'Некий Автор'


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve, approve and look at every page, with
    the scripts and credit types of the site."""
    call_command('loaddata', 'script', verbosity=0)
    for name, id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=id, defaults={'name': name, 'sort_code': id})
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


def _cyrillic_name(number):
    """
    Create a creator with the Latin official name OFFICIAL and number and
    one Cyrillic name, CYRILLIC and number, the official name of the
    Cyrillic script as the only name in it. Return the Cyrillic name.
    """
    official = '%s %d' % (OFFICIAL, number)
    cyrillic = '%s %d' % (CYRILLIC, number)
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, in_script_id=Script.PKS['Latn'])
    return CreatorNameDetail.objects.create(
        name=cyrillic, sort_name=cyrillic, creator=creator,
        in_script_id=Script.PKS['Cyrl'])


def _add_credited(client, editor, issue, sequences, credits):
    """
    Reserve issue and add sequences sequences, each with credits credited
    pencils credits set to the Cyrillic name of a creator of its own.
    Return the changeset and the texts the credits show to a reader of
    English.
    """
    changeset = _reserve(client, editor, issue)
    comic = StoryType.objects.get(name='comic story')
    texts = []
    for sequence in range(sequences):
        revision = StoryRevision.objects.create(
          changeset=changeset, issue=issue, type=comic,
          sequence_number=sequence, page_count=1, no_script=True,
          no_inks=True, no_colors=True, no_letters=True, no_editing=True)
        for credit in range(credits):
            number = sequence * credits + credit
            StoryCreditRevision.objects.create(
              changeset=changeset, story_revision=revision,
              creator=_cyrillic_name(number), is_credited=True,
              credit_type=CreditType.objects.get(id=CREDIT_TYPES['pencils']))
            texts.append('%s %d [%s %d]</a> (credited)' % (
                CYRILLIC, number, OFFICIAL, number))
    return changeset, texts


def _counted(client, url):
    """
    Return the content of the page at url, as a reader of English gets
    it, and the number of its queries, after a first request that fills
    the caches of the site.
    """
    client.get(url, HTTP_ACCEPT_LANGUAGE='en')
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
    assert response.status_code == 200
    return response.content.decode(), len(queries)


def _preview_url(changeset):
    """The preview of the issue change of changeset."""
    return reverse('preview_revision',
                   kwargs={'model_name': 'issue',
                           'id': changeset.issuerevisions.get().id})


@pytest.mark.django_db
def test_the_preview_reads_the_names_in_constant_queries(
      client, editor, any_added_issue):
    """
    The preview of an issue change of one sequence with three credited
    credits set to the Cyrillic name of Latin official creators, to a
    reader of English, runs as many queries as the preview of a change
    of one sequence with one such credit, and shows every credit as
    "<Cyrillic> [<Latin>] (credited)".
    """
    pages = []
    for issue, credits in ((any_added_issue, 1),
                           (_another_issue(editor, any_added_issue), 3)):
        changeset, texts = _add_credited(client, editor, issue, 1, credits)
        content, count = _counted(client, _preview_url(changeset))
        for text in texts:
            assert text in content
        pages.append(count)

    assert pages[1] == pages[0]


@pytest.mark.django_db
def test_the_preview_reads_the_names_of_more_sequences_at_once(
      client, editor, any_added_issue):
    """
    The preview of an issue change of two sequences, each with a credited
    credit set to the Cyrillic name of a Latin official creator, to a
    reader of English, reads the credit and name tables (CREDIT_TABLES)
    as often as the preview of a change of one such sequence, and shows
    every credit as "<Cyrillic> [<Latin>] (credited)". The other reads
    of each sequence on the page are not counted here.
    """
    reads = []
    for issue, sequences in ((any_added_issue, 1),
                             (_another_issue(editor, any_added_issue), 2)):
        changeset, texts = _add_credited(client, editor, issue, sequences,
                                         1)
        url = _preview_url(changeset)
        client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        assert response.status_code == 200
        content = response.content.decode()
        for text in texts:
            assert text in content
        reads.append({table: len(_statements(queries, table))
                      for table in CREDIT_TABLES})

    assert reads[1] == reads[0]


@pytest.mark.django_db
@pytest.mark.parametrize('language', ['en', 'ja', 'bg'])
def test_the_credit_history_shows_a_credit_alike_in_all_rows(
      client, editor, any_added_issue, language):
    """
    The credit history of the pencils of a sequence approved with a
    credited credit set to a Cyrillic name, then with a second one, shows
    the first credit in the same words in the row of the first change and
    in both columns of the next, as stored, whatever the languages of the
    browser: the window compares changes.
    """
    changeset, _ = _add_credited(client, editor, any_added_issue, 1, 1)
    _approve(changeset)
    second = _reserve(client, editor, any_added_issue)
    StoryCreditRevision.objects.create(
      changeset=second, story_revision=second.storyrevisions.get(),
      creator=_cyrillic_name(1), is_credited=True,
      credit_type=CreditType.objects.get(id=CREDIT_TYPES['pencils']))
    _approve(second)
    story = any_added_issue.active_stories().get()

    content = client.get(reverse('credit_type_history', kwargs={
        'story_id': story.id, 'credit_type': 'pencils'}),
        HTTP_ACCEPT_LANGUAGE=language).content.decode()

    first, change = [
        [re.sub(r'<[^>]+>', '', cell).strip()
         for cell in re.findall(r'<td>(.*?)</td>', row, re.S)][2:]
        for row in content.split('<tr>')[2:]]
    stored = '%s %%d (credited as %s %%d)' % (OFFICIAL, CYRILLIC)
    assert first == [stored % (0, 0), '']
    assert change == [stored % (0, 0),
                      '; '.join([stored % (0, 0), stored % (1, 1)])]


def _unmarked_cyrillic_credit(story, number):
    """
    Add to story an uncredited pencils credit of a creator with a Latin
    official name and two unmarked Cyrillic names, set to the second
    Cyrillic name: a name that is not the official name of its script.
    Return the official name and the name.
    """
    official = '%s %d' % (OFFICIAL, number)
    cyrillic = '%s %d' % (CYRILLIC, number)
    other = 'Другой Автор %d' % number
    creator = Creator.objects.create(
        gcd_official_name=official, sort_name=official,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name=official, sort_name=official, creator=creator,
        is_official_name=True, in_script_id=Script.PKS['Latn'])
    CreatorNameDetail.objects.create(
        name=other, sort_name=other, creator=creator,
        in_script_id=Script.PKS['Cyrl'])
    name = CreatorNameDetail.objects.create(
        name=cyrillic, sort_name=cyrillic, creator=creator,
        in_script_id=Script.PKS['Cyrl'])
    StoryCredit.objects.create(
        creator=name, story=story,
        credit_type=CreditType.objects.get(id=CREDIT_TYPES['pencils']))
    return official, cyrillic


@pytest.mark.django_db
def test_the_variant_preview_grid_reads_the_names_in_constant_queries(
      client, editor, any_added_variant_rev):
    """
    The preview of a variant-add change whose base issue is not in the
    change, in its grid view (Story.creator_credits of the published
    sequences of the base issue, loaded with their credits), to a reader
    of English, reads the name and creator tables as often with three
    uncredited credits, set to an unmarked Cyrillic name of Latin
    official creators, as with one, and shows each credit as
    "<official> (<Cyrillic name>)", as on beta.

    Only the name reads are counted here: the other tables of the
    credits are counted by
    test_the_variant_preview_reads_the_credits_of_more_base_sequences.
    """
    story = Story.objects.create(
        issue=any_added_variant_rev.variant_of, sequence_number=1,
        type=StoryType.objects.get(name='comic story'), title='Test Story',
        page_count=1)
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue',
                          'id': any_added_variant_rev.id})
    client.force_login(editor)
    names = []
    reads = []
    for number in (0, 1, 2):
        names.append(_unmarked_cyrillic_credit(story, number))
        if number == 1:
            continue
        client.get(url, {'display': 'grid'}, HTTP_ACCEPT_LANGUAGE='en')
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, {'display': 'grid'},
                                  HTTP_ACCEPT_LANGUAGE='en')
        assert response.status_code == 200
        content = response.content.decode()
        for official, cyrillic in names:
            assert '%s</a> (<a ' % official in content
            assert '%s</a>)' % cyrillic in content
        reads.append({table: len(_statements(queries, table))
                      for table in ('gcd_creator_name_detail',
                                    'gcd_creator')})

    assert reads[1] == reads[0]


def _variant_with_base_in_change(editor, issue, credits, offset):
    """
    Open a variant-add change of issue that also changes issue itself:
    one sequence of issue with credits credited pencils credits, set to
    the Cyrillic names of creators offset and on. Return the revision of
    the variant and the texts the credits show to a reader of English.
    """
    comic = StoryType.objects.get(name='comic story')
    changeset = Changeset.objects.create(
      state=states.OPEN, indexer=editor, change_type=CTYPES['variant_add'])
    IssueRevision.objects.create(
      changeset=changeset, issue=issue, series=issue.series,
      number=issue.number, indicia_publisher=issue.indicia_publisher)
    revision = StoryRevision.objects.create(
      changeset=changeset, issue=issue, type=comic, sequence_number=1,
      page_count=1, no_script=True, no_inks=True, no_colors=True,
      no_letters=True, no_editing=True)
    texts = []
    for credit in range(credits):
        number = offset + credit
        StoryCreditRevision.objects.create(
          changeset=changeset, story_revision=revision,
          creator=_cyrillic_name(number), is_credited=True,
          credit_type=CreditType.objects.get(id=CREDIT_TYPES['pencils']))
        texts.append('%s %d [%s %d]</a> (credited)' % (
            CYRILLIC, number, OFFICIAL, number))
    variant = IssueRevision.objects.create(
      changeset=changeset, variant_of=issue, variant_name='Shiny',
      series=issue.series, indicia_publisher=issue.indicia_publisher)
    return variant, texts


@pytest.mark.django_db
def test_the_variant_preview_with_its_base_reads_the_names_at_once(
      client, editor, any_added_issue):
    """
    The preview of a variant-add change that also changes its base
    issue, whose sequence has three credited credits set to the Cyrillic
    name of Latin official creators, to a reader of English, reads the
    name table as often as with one such credit, and shows every credit
    as "<Cyrillic> [<Latin>] (credited)".
    """
    client.force_login(editor)
    reads = []
    for issue, credits, offset in ((any_added_issue, 1, 0),
                                   (_another_issue(editor, any_added_issue),
                                    3, 10)):
        variant, texts = _variant_with_base_in_change(editor, issue,
                                                      credits, offset)
        url = reverse('preview_revision',
                      kwargs={'model_name': 'issue', 'id': variant.id})
        client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        assert response.status_code == 200
        content = response.content.decode()
        for text in texts:
            assert text in content
        reads.append(len(_statements(queries, 'gcd_creator_name_detail')))

    assert reads[1] == reads[0]


@pytest.mark.django_db
def test_the_credit_history_starts_with_the_first_revision(
      client, editor, any_added_issue):
    """
    The credit history of the pencils of a sequence approved twice, first
    with a credited credit of one creator, then changed to a credited
    credit of another creator, starts with a row of the first approved
    change: its link to that change and the first creator's credit as
    stored, "<Latin> (credited as <Cyrillic>)", not the second creator's
    credit.
    """
    changeset, _ = _add_credited(client, editor, any_added_issue, 1, 1)
    _approve(changeset)
    second = _reserve(client, editor, any_added_issue)
    credit = StoryCreditRevision.objects.get(changeset=second)
    credit.creator = _cyrillic_name(1)
    credit.save()
    _approve(second)
    story = any_added_issue.active_stories().get()
    content, _ = _counted(client, reverse(
        'credit_type_history',
        kwargs={'story_id': story.id, 'credit_type': 'pencils'}))

    first_row = content.split('</th>')[-1].split('</tr>')[1]
    assert reverse('compare', kwargs={'id': changeset.id}) in first_row
    assert '%s 0 (credited as %s 0)' % (OFFICIAL, CYRILLIC) in re.sub(
        r'<[^>]+>', '', first_row)
    assert '%s 1' % CYRILLIC not in first_row


@pytest.mark.django_db
def test_the_editing_history_starts_with_what_the_first_change_held(
      client, editor, any_added_issue):
    """
    The history of the editing credits of an issue whose first approved
    change is a bulk change without credits starts with the editing text
    of that change alone, not with the credit nor the editing text of the
    second approved change.
    """
    issue = any_added_issue
    first = issue.revisions.get()
    first.editing = 'Text Editor'
    first.save()
    Changeset.objects.filter(id=first.changeset_id).update(
      change_type=CTYPES['issue_bulk'], state=states.APPROVED)
    second = _reserve(client, editor, issue)
    second.issuerevisions.update(editing='Second Editor')
    IssueCreditRevision.objects.create(
      changeset=second, issue_revision=second.issuerevisions.get(),
      creator=_cyrillic_name(1), is_credited=True,
      credit_type=CreditType.objects.get(id=CREDIT_TYPES['editing']))
    _approve(second)
    assert issue.active_credits.filter(
      creator__name='%s 1' % CYRILLIC).exists()

    content = client.get(reverse('issue_credit_type_history', kwargs={
        'issue_id': issue.id, 'credit_type': 'editing'})).content.decode()

    rows = content.split('</th>')[-1].split('</tr>')
    assert '<td>Text Editor</td>' in rows[1]
    assert reverse('compare', kwargs={'id': second.id}) in rows[2]
    assert 'Second' in rows[2]


@pytest.mark.django_db
def test_the_credit_history_starts_with_the_role_of_the_first_change(
      client, editor, any_added_issue):
    """
    The first row of the pencils history of a sequence shows what the
    first approved change held for the pencils: the text of the field,
    escaped, and the active pencils credit with its source, not a credit
    of another role nor a deleted one.
    """
    changeset, _ = _add_credited(client, editor, any_added_issue, 1, 1)
    _approve(changeset)
    revision = changeset.storyrevisions.get()
    revision.pencils = 'Pen & Co'
    revision.save()
    changeset.storycreditrevisions.update(is_sourced=True,
                                          sourced_by='Some Source')
    for number, role, deleted in ((1, 'inks', False), (2, 'pencils', True)):
        StoryCreditRevision.objects.create(
          changeset=changeset, story_revision=revision, deleted=deleted,
          creator=_cyrillic_name(number), is_credited=True,
          credit_type=CreditType.objects.get(id=CREDIT_TYPES[role]))
    story = any_added_issue.active_stories().get()

    content = client.get(reverse('credit_type_history', kwargs={
        'story_id': story.id, 'credit_type': 'pencils'})).content.decode()

    first_row = content.split('</th>')[-1].split('</tr>')[1]
    held = re.findall(r'<td>(.*?)</td>', first_row, re.S)[2]
    assert re.sub(r'<[^>]+>', '', held) == (
      'Pen &amp; Co; %s 0 (credited as %s 0) (sourced: Some Source)'
      % (OFFICIAL, CYRILLIC))


def _own_cover_reads(client, variant_rev, base_type):
    """
    Give the base issue of the variant-add change of variant_rev, not in
    the change, a first sequence of type base_type, and the variant its
    own cover sequence with a credited pencils, inks and colors credit,
    set to the Cyrillic names of Latin official creators. Return the
    reads of the name table by the preview of the variant, to a reader of
    English, with the first and with all three credits; each preview
    shows every credit as "<Cyrillic> [<Latin>] (credited)".
    """
    Story.objects.create(
        issue=variant_rev.variant_of, sequence_number=0,
        type=StoryType.objects.get(name=base_type), title='Base',
        page_count=1)
    own_cover = StoryRevision.objects.create(
      changeset=variant_rev.changeset, issue=None,
      type=StoryType.objects.get(name='cover'), sequence_number=0,
      page_count=1, no_script=True, no_inks=True, no_colors=True,
      no_letters=True, no_editing=True)
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue', 'id': variant_rev.id})
    texts = []
    reads = []
    for number, role in enumerate(('pencils', 'inks', 'colors')):
        StoryCreditRevision.objects.create(
          changeset=variant_rev.changeset, story_revision=own_cover,
          creator=_cyrillic_name(number), is_credited=True,
          credit_type=CreditType.objects.get(id=CREDIT_TYPES[role]))
        texts.append('%s %d [%s %d]</a> (credited)' % (
            CYRILLIC, number, OFFICIAL, number))
        if number == 1:
            continue
        client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        with CaptureQueriesContext(connection) as queries:
            response = client.get(url, HTTP_ACCEPT_LANGUAGE='en')
        assert response.status_code == 200
        content = response.content.decode()
        for text in texts:
            assert text in content
        reads.append(len(_statements(queries, 'gcd_creator_name_detail')))
    return reads


@pytest.mark.django_db
def test_the_variant_own_cover_reads_the_names_at_once(
      client, editor, any_added_variant_rev):
    """
    The preview of a variant-add change, base issue not in the change,
    of a variant with a cover of its own (variant_cover_status 3) that
    replaces the cover sequence of the base issue, reads the name table
    as often with a pencils, an inks and a colors credit on that cover,
    set to the Cyrillic name of Latin official creators, as with one.
    """
    client.force_login(editor)
    reads = _own_cover_reads(client, any_added_variant_rev, 'cover')

    assert reads[1] == reads[0]


@pytest.mark.django_db
def test_the_variant_cover_beside_a_base_without_one_reads_names_at_once(
      client, editor, any_added_variant_rev):
    """
    The preview of a variant-add change, base issue not in the change,
    whose base issue starts with a comic story and has no cover sequence,
    shows the cover sequence of the variant itself; it reads the name
    table as often with a pencils, an inks and a colors credit on that cover,
    set to the Cyrillic name of Latin official creators, as with one.
    """
    client.force_login(editor)
    reads = _own_cover_reads(client, any_added_variant_rev, 'comic story')

    assert reads[1] == reads[0]


# The tables of the credits, the creators, their names and their
# portraits, which the grid view of the preview reads for its cards.
GRID_TABLES = CREDIT_TABLES + ('gcd_image',)
# A card of the grid view (gcd/details/tw_single_story.html): the link to
# the creator, the credit as display_credit shows it and the role text.
GRID_CARD = re.compile(
    r"<a href='(/creator/\d+/)'></a>.*?<div>\s*(.*?)\s*</div>\s*"
    r"<div>\s*(.*?)\s*</div>", re.DOTALL)


def _page_reads(client, url, display, tables):
    """
    Return the content of the page at url in the display view ('list' or
    'grid'), as a reader of English gets it, and the number of its
    statements on each of tables, after a first request that fills the
    caches of the site.
    """
    client.get(url, {'display': display}, HTTP_ACCEPT_LANGUAGE='en')
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url, {'display': display},
                              HTTP_ACCEPT_LANGUAGE='en')
    assert response.status_code == 200
    return response.content.decode(), {
        table: len(_statements(queries, table)) for table in tables}


@pytest.mark.django_db
def test_the_preview_grid_reads_the_credits_of_more_sequences_at_once(
      client, editor, any_added_issue):
    """
    The grid view of the preview of an issue change of three sequences,
    each with a credited credit set to the Cyrillic name of a Latin
    official creator, reads the tables of the credits, the creators,
    their names and their portraits (GRID_TABLES) as often as that of a
    change of one such sequence, and shows one card per credit, with the
    link to its creator and the role "pencils".
    """
    reads = []
    for issue, sequences in ((any_added_issue, 1),
                             (_another_issue(editor, any_added_issue), 3)):
        changeset, texts = _add_credited(client, editor, issue, sequences,
                                         1)
        content, counts = _page_reads(client, _preview_url(changeset),
                                      'grid', GRID_TABLES)
        creators = [credit.creator.creator.get_absolute_url()
                    for credit in StoryCreditRevision.objects.filter(
                      changeset=changeset).order_by('story_revision__'
                                                    'sequence_number')]
        cards = GRID_CARD.findall(content)
        assert [(card[0], card[2]) for card in cards] == \
            [(creator, 'pencils') for creator in creators]
        reads.append(counts)

    assert reads[1] == reads[0]


@pytest.mark.django_db
def test_the_preview_grid_shows_the_credits_in_order_with_their_roles(
      client, editor, any_added_issue):
    """
    The grid view of the preview of an issue change of one sequence with
    a pencils credit with the credit name "breakdowns", added first, and
    a script credit of another creator shows the script card first, then
    the pencils card with the role "pencils (breakdowns)", as before.
    The grid works on copies of the credits loaded with the sequence: a
    second reading gives the same roles and the loaded pencils credit
    keeps its credit name.
    """
    changeset, _ = _add_credited(client, editor, any_added_issue, 1, 1)
    pencils = StoryCreditRevision.objects.get(changeset=changeset)
    pencils.credit_name = 'breakdowns'
    pencils.save()
    script = StoryCreditRevision.objects.create(
      changeset=changeset, story_revision=pencils.story_revision,
      creator=_cyrillic_name(1), is_credited=True,
      credit_type=CreditType.objects.get(id=CREDIT_TYPES['script']))

    content, _ = _page_reads(client, _preview_url(changeset), 'grid', ())

    cards = list(GRID_CARD.finditer(content))
    assert [(card[1], card[3]) for card in cards] == [
        (script.creator.creator.get_absolute_url(), 'script'),
        (pencils.creator.creator.get_absolute_url(),
         'pencils (breakdowns)')]
    preview = PreviewIssue.init(changeset.issuerevisions.get())
    story = preview.shown_stories()[1][0]
    for reading in range(2):
        assert [credit.credit_type_name
                for credit in story.creator_credits.values()] == \
            ['script', 'pencils (breakdowns)']
    assert [credit.credit_name
            for credit in story.revision.story_credit_revisions.all()
            if credit.id == pencils.id] == ['breakdowns']


@pytest.mark.django_db
def test_the_preview_grid_shows_the_credit_names_on_the_cards(
      client, editor, any_added_issue):
    """
    The grid view of the preview of an issue change of one sequence with
    two credited pencils credits, each set to the Cyrillic name of a
    Latin official creator, shows on each card the credit as the issue
    page shows it to a reader of English: the linked "<Cyrillic>
    [<Latin>]", then "(credited)" (Creator.display_credit, PR #1293).
    """
    changeset, texts = _add_credited(client, editor, any_added_issue, 1, 2)
    creators = [credit.creator.creator.get_absolute_url()
                for credit in StoryCreditRevision.objects.filter(
                  changeset=changeset).order_by('id')]

    content, _ = _page_reads(client, _preview_url(changeset), 'grid', ())

    cards = GRID_CARD.findall(content)
    assert [(card[0], card[1]) for card in cards] == [
        (creator, '<a href="%s">%s' % (creator, text))
        for creator, text in zip(creators, texts)]


@pytest.mark.django_db
def test_the_preview_grid_shows_the_source_of_a_credit_as_text(
      client, editor, any_added_issue):
    """
    The grid view of the preview of an issue change of one sequence with
    two credited pencils credits, the first with a source, shows on the
    first card the credit with "(sourced: <text of the source>)", as
    Compare Changes does, and no link to the source: that link takes the
    id of a published credit (credit_source in gcd/views/details.py) and
    the card has the id of a revision. The second card names no source.
    """
    changeset, texts = _add_credited(client, editor, any_added_issue, 1, 2)
    sourced = StoryCreditRevision.objects.filter(
      changeset=changeset).order_by('id').first()
    sourced.is_sourced = True
    sourced.sourced_by = 'Letter from the artist & editor'
    sourced.save()

    content, _ = _page_reads(client, _preview_url(changeset), 'grid', ())

    first, second = [card[1] for card in GRID_CARD.findall(content)]
    assert first.endswith(
        '%s (sourced: Letter from the artist &amp; editor)' % texts[0])
    assert '/source/' not in first
    assert second.endswith(texts[1])
    assert 'sourced' not in second


class _ElementsAround(HTMLParser):
    """
    The class names of the elements around the first place of a page that
    shows text, from the outermost to the innermost, in found.
    """

    VOID = {'area', 'base', 'br', 'col', 'embed', 'hr', 'img', 'input',
            'link', 'meta', 'source', 'track', 'wbr'}

    def __init__(self, text):
        """Look for text."""
        super().__init__()
        self.text = text
        self.open = []
        self.found = None

    def handle_starttag(self, tag, attrs):
        """Open an element, unless it has no content."""
        if tag not in self.VOID:
            self.open.append((tag, (dict(attrs).get('class') or '').split()))

    def handle_endtag(self, tag):
        """Close the last open element of tag; without one, do nothing,
        as a browser does."""
        for place in range(len(self.open) - 1, -1, -1):
            if self.open[place][0] == tag:
                del self.open[place:]
                break

    def handle_data(self, data):
        """Keep the elements open at the first place of the text."""
        if self.found is None and self.text in data:
            self.found = [names for _, names in self.open]


def _class_rules():
    """
    Return the declarations of output.css, the style sheet of the site,
    for each class with a rule of its own for every width of the window.
    """
    css = Path(finders.find('css/output.css')).read_text(encoding='utf-8')
    rules = {}
    for selector, body in re.findall(
            r'^\.((?:\\[0-9a-f]+ |\\.|[\w-])+) \{\n(.*?)^\}', css,
            re.MULTILINE | re.DOTALL):
        name = re.sub(r'\\([0-9a-f]+) ',
                      lambda code: chr(int(code[1], 16)), selector)
        name = re.sub(r'\\(.)', r'\1', name)
        rules.setdefault(name, {}).update(
          re.findall(r'^\s+([\w-]+): (.*);$', body, re.MULTILINE))
    return rules


@pytest.mark.django_db
def test_a_long_source_stays_inside_its_card_in_the_preview_grid(
      client, editor, any_added_issue):
    """
    The grid view of the preview of an issue change whose credit has as
    source a web address of 255 characters without a space, the longest
    the field takes, breaks the address inside the width of the page: in
    the style sheet of the site the text around it may break inside a
    word, the cards go on to a new row, and the column that holds them
    may be narrower than its longest word. Without the first the address
    runs out of its card, without the last the card grows wider than the
    page.
    """
    changeset, _ = _add_credited(client, editor, any_added_issue, 1, 1)
    address = 'https://example.com/'.ljust(255, 'a')
    credit = StoryCreditRevision.objects.get(changeset=changeset)
    credit.is_sourced = True
    credit.sourced_by = address
    credit.save()

    content, _ = _page_reads(client, _preview_url(changeset), 'grid', ())

    page = _ElementsAround(address)
    page.feed(content)
    rules = _class_rules()
    # from the innermost element out: overflow-wrap is inherited, so the
    # nearest element that sets it decides
    around = [{key: value for name in names
               for key, value in rules.get(name, {}).items()}
              for names in reversed(page.found)]
    wraps = [style['overflow-wrap'] for style in around
             if 'overflow-wrap' in style]
    rows, grid = [next(style for style in around
                       if style.get('display') == display)
                  for display in ('flex', 'grid')]
    assert wraps[:1] == ['break-word']
    assert rows.get('flex-wrap') == 'wrap'
    assert grid.get('grid-template-columns', '').startswith('minmax(0,')


def _base_sequences(issue, first, count):
    """
    Add to issue, published, count comic stories numbered first and on,
    each with a credited pencils credit set to the Cyrillic name of a
    Latin official creator of its own. Return the texts the credits show
    to a reader of English.
    """
    texts = []
    for number in range(first, first + count):
        story = Story.objects.create(
            issue=issue, sequence_number=number,
            type=StoryType.objects.get(name='comic story'),
            title='Base %d' % number, page_count=1)
        StoryCredit.objects.create(
            creator=_cyrillic_name(number), story=story, is_credited=True,
            credit_type=CreditType.objects.get(id=CREDIT_TYPES['pencils']))
        texts.append('%s %d [%s %d]</a> (credited)' % (
            CYRILLIC, number, OFFICIAL, number))
    return texts


@pytest.mark.django_db
@pytest.mark.parametrize('display', ['list', 'grid'])
def test_the_variant_preview_reads_the_credits_of_more_base_sequences(
      client, editor, any_added_variant_rev, display):
    """
    The preview of a variant-add change whose base issue is not in the
    change shows the published sequences of the base issue. In the list
    and in the grid view, to a reader of English, it reads the tables
    of the credits, the creators, their names and their portraits as
    often when the base issue has three sequences, each with a credited
    credit set to the Cyrillic name of a Latin official creator, as when
    it has one, and shows every credit as "<Cyrillic> [<Latin>]
    (credited)".
    """
    tables = ('gcd_story_credit',) + GRID_TABLES
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue',
                          'id': any_added_variant_rev.id})
    client.force_login(editor)
    base = any_added_variant_rev.variant_of
    texts = []
    reads = []
    for first, count in ((1, 1), (2, 2)):
        texts += _base_sequences(base, first, count)
        content, counts = _page_reads(client, url, display, tables)
        for text in texts:
            assert text in content
        reads.append(counts)

    assert reads[1] == reads[0]


@pytest.mark.django_db
def test_the_variant_preview_reads_the_base_sequences_with_their_type(
      client, editor, any_added_variant_rev):
    """
    The preview of a variant-add change whose base issue is not in the
    change reads the types of the published sequences of the base issue
    with the sequences, never the type of one sequence on its own.
    """
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue',
                          'id': any_added_variant_rev.id})
    client.force_login(editor)
    _base_sequences(any_added_variant_rev.variant_of, 1, 3)

    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)

    assert 'Base 3' in response.content.decode()
    assert [query['sql'] for query in queries.captured_queries
            if 'FROM `gcd_story_type` WHERE' in query['sql']] == []


@pytest.mark.django_db
def test_the_variant_preview_shows_the_base_sequences_in_their_order(
      client, editor, any_added_variant_rev):
    """
    The preview of a variant-add change whose base issue is not in the
    change shows the published sequences of the base issue in the order
    of their sequence numbers, as the issue page does, also when they
    were added in another order.
    """
    base = any_added_variant_rev.variant_of
    for number in (3, 1, 2):
        _base_sequences(base, number, 1)
    url = reverse('preview_revision',
                  kwargs={'model_name': 'issue',
                          'id': any_added_variant_rev.id})
    client.force_login(editor)

    content, _ = _page_reads(client, url, 'list', ())

    titles = re.findall(r'Base (\d+)', content)
    assert sorted(set(titles)) == ['1', '2', '3']
    assert list(dict.fromkeys(titles)) == ['1', '2', '3']
