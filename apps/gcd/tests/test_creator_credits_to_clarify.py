# -*- coding: utf-8 -*-
"""Tests of the lists of the credits to clarify of a creator."""

import re

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (CodeNumberType, CreditType, Feature,
                             FeatureNameDetail, FeatureType, Issue,
                             IssueCredit, Publisher, PublisherCodeNumber,
                             Series, Story, StoryCredit, StoryType)
from apps.gcd.models.creator import (Creator, CreatorNameDetail,
                                     CreatorSignature, NAME_TYPES, NameType)
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (CTYPES, Changeset, CreatorNameDetailRevision,
                            CreatorRevision)
from apps.stddata.models import Country, Date, Language, Script

LINK = re.compile(r"""href=['"]([^'"]+)['"]>Sequences to be Clarified<""")
ISSUE_LINK = re.compile(r"""href=['"]([^'"]+)['"]>Issues to be Clarified<""")
NOTE = 'Non-official name selected without credited-flag'
# the line that the lists of credits of the site show under their heading
DISCLAIMER = ('Text credits are currently being migrated to links. '
              'Therefore not all credits in our database are shown here.')
LISTS = ['creator_sequences_to_clarify', 'creator_edited_issues_to_clarify']


@pytest.fixture
def world(db):
    """A creator with its official name and an issue for the stories."""
    latin = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    country = Country.objects.get_or_create(
        id=912, defaults={'code': 'q2', 'name': 'Testland E'})[0]
    language = Language.objects.get_or_create(
        id=912, defaults={'code': 'q3', 'name': 'Testish E'})[0]
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1970)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1970,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1970')
    issue = Issue.objects.create(number='1', series=series, sort_code=1,
                                 publication_date='1970')
    creator = Creator.objects.create(
        gcd_official_name='Some Writer', sort_name='Writer, Some',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    official = CreatorNameDetail.objects.create(
        name='Some Writer', creator=creator, is_official_name=True,
        in_script=latin)
    return {'creator': creator, 'official': official, 'issue': issue,
            'script': latin}


def _credit(world, name, type_name=None, script=None, **fields):
    """Return a credit under a new name of the creator, on a new story."""
    name_type = None
    if type_name:
        name_type = NameType.objects.get_or_create(
            id=NAME_TYPES[type_name], defaults={'type': type_name})[0]
    detail = CreatorNameDetail.objects.create(
        name=name, creator=world['creator'], type=name_type,
        in_script=script or world['script'])
    story = Story.objects.create(
        issue=world['issue'], sequence_number=Story.objects.count(),
        type=StoryType.objects.get_or_create(
            name='to-check-sequence', defaults={'sort_code': 99012})[0])
    return StoryCredit.objects.create(
        creator=detail, story=story, credit_type=CreditType.objects
        .get_or_create(id=CREDIT_TYPES['script'],
                       defaults={'name': 'script', 'sort_code': 1})[0],
        **fields)


def _issue_credit(world, detail, **fields):
    """Return an editing credit under the name detail, on a new issue."""
    number = Issue.objects.count() + 1
    issue = Issue.objects.create(
        number=str(number), series=world['issue'].series, sort_code=number,
        publication_date='1970')
    return IssueCredit.objects.create(
        creator=detail, issue=issue,
        credit_type=CreditType.objects.get_or_create(
            id=CREDIT_TYPES['editing'],
            defaults={'name': 'editing', 'sort_code': 6})[0],
        **fields)


def _links(client, creator):
    """Return the addresses of the two lists that the creator page links."""
    page = client.get(reverse('show_creator', args=[creator.id]))
    assert page.status_code == 200
    page = page.content.decode()
    return LINK.findall(page), ISSUE_LINK.findall(page)


def _listed(client, creator, link=LINK):
    """Follow the link of the creator page; return the listed objects."""
    page = client.get(reverse('show_creator', args=[creator.id]))
    links = link.findall(page.content.decode())
    assert len(links) == 1
    response = client.get(links[0])
    assert response.status_code == 200
    return set(response.context['table'].data.data)


def test_lists_the_credits_that_show_the_note(world, client):
    """Only the stories whose credit gets the note of the compare page."""
    credits = [
        _credit(world, 'S. Writer'),
        _credit(world, 'Writer S.', is_credited=True),
        _credit(world, 'Writer Studio', 'studio'),
        _credit(world, 'S. W. Smith', 'misspelled'),
        _credit(world, 'S. Writer Jr.', deleted=True),
    ] + [_credit(world, 'Writer %s' % kind, kind)
         for kind in ('house', 'ghost', 'joint')]
    other_script = Script.objects.get_or_create(
        code='Qabx', defaults={'number': 949, 'name': 'Test Script E'})[0]
    credits.append(_credit(world, 'Writer Name E', script=other_script))
    # a credit under a deleted name stays out too
    removed = _credit(world, 'Removed Name').creator
    CreatorNameDetail.objects.filter(id=removed.id).update(deleted=True)
    # not credited, but under the official name: the story stays out
    StoryCredit.objects.create(creator=world['official'],
                               story=credits[1].story,
                               credit_type=credits[1].credit_type)

    listed = _listed(client, world['creator'])

    expected = {credits[0].story, credits[3].story}
    assert listed == expected
    shown = {credit.story for credit in credits if not credit.deleted and
             NOTE in credit.creator.display_credit(credit, compare=True)}
    assert shown == expected


def test_link_only_for_a_creator_with_other_names(world, client):
    """The creator page links the list once the creator has other names."""
    page = client.get(reverse('show_creator', args=[world['creator'].id]))
    assert not LINK.findall(page.content.decode())

    _credit(world, 'S. Writer')

    assert _listed(client, world['creator'])


def test_lists_the_issues_whose_editing_credit_shows_the_note(world, client):
    """The editing credits of issues get the same note and their own list."""
    names = {kind: _credit(world, 'Editor %s' % kind, kind).creator
             for kind in (None, 'misspelled', 'house', 'studio', 'ghost',
                          'joint')}
    other_script = Script.objects.get_or_create(
        code='Qabx', defaults={'number': 949, 'name': 'Test Script E'})[0]
    names['script'] = _credit(world, 'Editor Name E',
                              script=other_script).creator
    names['official'] = world['official']
    credits = {kind: _issue_credit(world, name)
               for kind, name in names.items()}
    credits['credited'] = _issue_credit(world, names[None], is_credited=True)
    _issue_credit(world, names[None], deleted=True)
    removed = _issue_credit(world, names[None])
    Issue.objects.filter(id=removed.issue_id).update(deleted=True)

    listed = _listed(client, world['creator'], ISSUE_LINK)

    expected = {credits[None].issue, credits['misspelled'].issue}
    assert listed == expected
    shown = {credit.issue for credit in credits.values()
             if NOTE in credit.creator.display_credit(credit, compare=True)}
    assert shown == expected


def test_each_link_only_when_its_list_has_rows(world, client):
    """No link opens an empty list, and each list has its own link."""
    creator = world['creator']
    # other names, but no credit that the lists hold
    credited = _credit(world, 'Credited Writer', is_credited=True)
    _credit(world, 'Removed Credit', deleted=True)
    _issue_credit(world, _credit(world, 'Writer Studio', 'studio').creator)
    removed = _credit(world, 'Removed Sequence')
    Story.objects.filter(id=removed.story_id).update(deleted=True)
    removed = _issue_credit(world, removed.creator)
    Issue.objects.filter(id=removed.issue_id).update(deleted=True)
    assert _links(client, creator) == ([], [])

    issue_credit = _issue_credit(world, credited.creator)
    links, issue_links = _links(client, creator)
    assert links == [] and len(issue_links) == 1
    assert _listed(client, creator, ISSUE_LINK) == {issue_credit.issue}

    IssueCredit.objects.filter(id=issue_credit.id).update(is_credited=True)
    credit = _credit(world, 'S. Writer')
    links, issue_links = _links(client, creator)
    assert len(links) == 1 and issue_links == []
    assert _listed(client, creator) == {credit.story}


def test_a_corrected_list_is_empty(world, client):
    """The address of a list stays valid once its credits are corrected."""
    credit = _credit(world, 'S. Writer')
    issue_credit = _issue_credit(world, credit.creator)
    links, issue_links = _links(client, world['creator'])
    StoryCredit.objects.filter(id=credit.id).update(is_credited=True)
    IssueCredit.objects.filter(id=issue_credit.id).update(is_credited=True)

    page = client.get(links[0])
    issue_page = client.get(issue_links[0])

    assert page.status_code == issue_page.status_code == 200
    assert 'No sequences found.' in page.content.decode()
    assert 'No issues found.' in issue_page.content.decode()


def test_only_the_names_of_the_creator_count(world, client):
    """A credit under another name of another creator is not listed."""
    credit = _credit(world, 'S. Writer')
    issue_credit = _issue_credit(world, credit.creator)
    other = Creator.objects.create(
        gcd_official_name='Other Writer', sort_name='Writer, Other',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(
        name='Other Writer', creator=other, is_official_name=True,
        in_script=world['script'])
    _issue_credit(world, _credit(dict(world, creator=other),
                                 'O. Writer').creator)

    creator = world['creator']
    assert _listed(client, creator) == {credit.story}
    assert _listed(client, creator, ISSUE_LINK) == {issue_credit.issue}


def test_preview_links_the_lists_of_the_creator(world, client):
    """
    The preview of a change of the creator links the same lists as its
    page; the preview of a new creator links none.
    """
    credit = _credit(world, 'S. Writer')
    _issue_credit(world, credit.creator)
    links, issue_links = _links(client, world['creator'])
    user = User.objects.create_superuser('preview-user', password='unused')
    client.force_login(user)
    changeset = Changeset.objects.create(
        state=states.OPEN, indexer=user, change_type=CTYPES['creator'])
    revision = CreatorRevision.objects.create(
        changeset=changeset, creator=world['creator'],
        gcd_official_name='Some Writer',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetailRevision.objects.create(
        changeset=changeset, creator_revision=revision,
        creator_name_detail=world['official'], creator=world['creator'],
        name='Some Writer', sort_name='Writer, Some',
        is_official_name=True, in_script=world['script'])

    page = client.get(reverse('preview_revision',
                              args=['creator', revision.id]))

    assert page.status_code == 200
    page = page.content.decode()
    assert LINK.findall(page) == links and len(links) == 1
    assert ISSUE_LINK.findall(page) == issue_links and len(issue_links) == 1

    CreatorRevision.objects.filter(id=revision.id).update(creator=None)
    page = client.get(reverse('preview_revision',
                              args=['creator', revision.id]))
    assert page.status_code == 200
    page = page.content.decode()
    assert LINK.findall(page) == ISSUE_LINK.findall(page) == []


def _full_row(world, number):
    """
    Add a sequence and an issue to the lists, with all that a row shows:
    a feature, a series and a publisher of its own, and a variant with
    its base issue and a publisher code number.
    """
    credit = _credit(world, 'S. Writer %d' % number)
    issue = _issue_credit(world, credit.creator).issue
    language = world['issue'].series.language
    publisher = Publisher.objects.create(
        name='Row Publisher %d' % number, year_began=1970,
        country=Country.objects.create(code='r%d' % number,
                                       name='Rowland %d' % number))
    series = Series.objects.create(
        name='Row Series %d' % number, sort_name='Row Series %d' % number,
        year_began=1970, country=publisher.country, language=language,
        publisher=publisher, is_comics_publication=True, has_gallery=False,
        publication_dates='1970')
    base = Issue.objects.create(number='1', series=series, sort_code=1,
                                publication_date='1970')
    Issue.objects.filter(id=issue.id).update(series=series, sort_code=2,
                                             variant_of=base)
    PublisherCodeNumber.objects.create(
        issue=issue, number='CODE-%d' % number,
        number_type=CodeNumberType.objects.get_or_create(
            id=1, defaults={'name': 'Test Code'})[0])
    # the name of an issue shows neither another code nor a deleted one
    PublisherCodeNumber.objects.create(
        issue=issue, number='OTHER-%d' % number,
        number_type=CodeNumberType.objects.get_or_create(
            id=2, defaults={'name': 'Other Code'})[0])
    PublisherCodeNumber.objects.create(
        issue=issue, number='REMOVED-%d' % number, deleted=True,
        number_type_id=1)
    feature = Feature.objects.create(
        name='Row Feature %d' % number, sort_name='Row Feature %d' % number,
        language=language, feature_type=FeatureType.objects.get_or_create(
            id=1, defaults={'name': 'Test Feature Type'})[0])
    Story.objects.filter(id=credit.story_id).update(issue=issue)
    credit.story.feature_name.add(FeatureNameDetail.objects.create(
        feature=feature, name=feature.name, sort_name=feature.name,
        is_official_name=True))


def _queries(client, address, rows, with_features):
    """Return the number of queries of a list that shows rows full rows."""
    with CaptureQueriesContext(connection) as context:
        response = client.get(address)
    assert response.status_code == 200
    page = response.content.decode()
    for number in range(1, rows + 1):
        assert 'Row Series %d</a>' % number in page
        assert 'Row Publisher %d</a>' % number in page
        assert '[unnamed variant] (CODE-%d)' % number in page
        assert ('Row Feature %d</a>' % number in page) == with_features
    return len(context.captured_queries)


@pytest.mark.parametrize('name', ['creator_sequences_to_clarify',
                                  'creator_edited_issues_to_clarify'])
def test_queries_do_not_grow_with_the_rows(world, client, name):
    """A list with 6 rows runs the queries of the list with 1 row."""
    address = reverse(name, args=[world['creator'].id])
    with_features = name == 'creator_sequences_to_clarify'
    _full_row(world, 1)
    # the first page also fills the caches of the site
    _queries(client, address, 1, with_features)
    one_row = _queries(client, address, 1, with_features)
    for number in range(2, 7):
        _full_row(world, number)

    assert _queries(client, address, 6, with_features) == one_row


@pytest.mark.parametrize('name', ['creator_sequences_to_clarify',
                                  'creator_edited_issues_to_clarify'])
def test_the_filters_of_a_list(world, client, name):
    """The form of a list offers its publishers and filters its rows."""
    address = reverse(name, args=[world['creator'].id])
    for number in (1, 2):
        _full_row(world, number)
    publisher = Publisher.objects.get(name='Row Publisher 1')

    page = client.get(address).content.decode()
    assert 'Filter Results' in page
    assert 'id="publisher_%d"' % publisher.id in page

    page = client.get(address, {'publisher': publisher.id}).content.decode()
    assert 'Row Series 1</a>' in page
    assert 'Row Series 2</a>' not in page


@pytest.mark.parametrize('name', ['creator_sequences_to_clarify',
                                  'creator_edited_issues_to_clarify'])
def test_queries_of_the_download_do_not_grow(world, client, name):
    """The download of a list has all its rows and the same queries."""
    client.force_login(User.objects.create_user('download-user'))
    address = reverse(name, args=[world['creator'].id])
    counts = []
    # the first download also fills the caches of the site
    for rows, new_rows in ((1, [1]), (1, []), (6, range(2, 7))):
        for number in new_rows:
            _full_row(world, number)
        with CaptureQueriesContext(connection) as context:
            response = client.get(address, {'_export': 'csv'})
        assert response.status_code == 200
        lines = response.content.decode().splitlines()[1:]
        assert len(lines) == rows
        for number in range(1, rows + 1):
            assert sum('Row Publisher %d' % number in line
                       for line in lines) == 1
        counts.append(len(context.captured_queries))
    assert counts[1] == counts[2]


def test_queries_of_the_page_do_not_grow_with_the_names(world, client):
    """The two links cost the same for 1 and for 6 other names."""
    creator = world['creator']
    address = reverse('show_creator', args=[creator.id])
    counts = []
    # the first page also fills the caches of the site
    for names in (1, 0, 5):
        for number in range(names):
            credit = _credit(world, 'S. Writer %d %d' % (names, number))
            _issue_credit(world, credit.creator)
        with CaptureQueriesContext(connection) as context:
            page = client.get(address).content.decode()
        assert LINK.search(page) and ISSUE_LINK.search(page)
        # the sources of each other name are read name by name on beta
        counts.append(len([query for query in context.captured_queries
                           if 'credit' in query['sql']]))
    assert counts[1] == counts[2]


# rows of the lists below: over three times the 101 rows that a page
# reads, MySQL sorts only the first rows, and in no fixed order when equal
EQUAL_ROWS = 320


@pytest.fixture
def equal_rows(world):
    """
    Lists whose rows are equal in the sorts by publisher and by date: the
    sequences of one issue, and the first issues of series with one name.
    """
    credit = _credit(world, 'S. Writer')
    issue_credit = _issue_credit(world, credit.creator)
    base = world['issue'].series
    Series.objects.bulk_create(
        Series(name='Equal Series', sort_name='Equal Series',
               year_began=1970, country=base.country,
               language=base.language, publisher=base.publisher,
               publication_dates='1970') for _ in range(EQUAL_ROWS))
    Issue.objects.bulk_create(
        Issue(number='1', series=series, sort_code=1,
              publication_date='1970')
        for series in Series.objects.filter(name='Equal Series'))
    issues = Issue.objects.filter(series__name='Equal Series')
    IssueCredit.objects.bulk_create(
        IssueCredit(creator=credit.creator, issue=issue,
                    credit_type=issue_credit.credit_type)
        for issue in issues)
    Story.objects.bulk_create(
        Story(issue=world['issue'], sequence_number=number,
              type=credit.story.type) for number in range(1, EQUAL_ROWS + 1))
    stories = Story.objects.filter(sequence_number__gt=0)
    StoryCredit.objects.bulk_create(
        StoryCredit(creator=credit.creator, story=story,
                    credit_type=credit.credit_type) for story in stories)
    return {'creator_sequences_to_clarify':
            {credit.story_id} | {story.id for story in stories},
            'creator_edited_issues_to_clarify':
            {issue_credit.issue_id} | {issue.id for issue in issues}}


def test_each_row_shows_on_one_page(world, equal_rows, client):
    """In every sort all the pages together show each row once."""
    wrong = []
    for name, ids in equal_rows.items():
        assert len(ids) == EQUAL_ROWS + 1
        address = reverse(name, args=[world['creator'].id])
        columns = client.get(address).context['table'].columns
        for column in columns:
            for sort in (column.name, '-' + column.name):
                shown = []
                for page in range(1, 5):
                    table = client.get(address, {'sort': sort, 'page': page})\
                                  .context['table']
                    shown += [row.record.id for row in table.paginated_rows]
                if sorted(shown) != sorted(ids):
                    wrong.append((name, sort, len(set(shown)), len(ids)))
    assert wrong == []


def _rows(client, creator, link=LINK):
    """Follow the link of the creator page; return the shown rows in order."""
    page = client.get(reverse('show_creator', args=[creator.id]))
    links = link.findall(page.content.decode())
    assert len(links) == 1
    response = client.get(links[0])
    assert response.status_code == 200
    return [row.record for row in response.context['table'].paginated_rows]


def _issue_of(world, sort_code):
    """Return a new issue of the test series at the place sort_code."""
    return Issue.objects.create(
        number='N%d' % sort_code, series=world['issue'].series,
        sort_code=sort_code, publication_date='1970')


def _other_creator(name, script):
    """Return a new creator with its official name in the given script."""
    creator = Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(name=name, creator=creator,
                                     is_official_name=True, in_script=script)
    return creator


@pytest.mark.parametrize('name', LISTS)
def test_a_list_says_that_text_credits_are_left_out(world, client, name):
    """Under its heading each list has the line on text credits."""
    _issue_credit(world, _credit(world, 'S. Writer').creator)
    item = 'issue' if 'issues' in name else 'sequence'

    page = client.get(reverse(name, args=[world['creator'].id]))

    page = ' '.join(page.content.decode().split())
    heading = '1 to 1 of 1 %s' % item
    assert heading in page and DISCLAIMER in page
    assert page.index(DISCLAIMER) > page.index(heading)


def test_sequences_come_by_issue(world, client):
    """With no sort chosen the sequences come in the order of the issues."""
    places = {}
    for sort_code in (3, 1, 2):
        credit = _credit(world, 'S. Writer %d' % sort_code)
        # after the issue of the world, whose place is 1
        Story.objects.filter(id=credit.story_id).update(
            issue=_issue_of(world, 10 + sort_code))
        places[credit.story_id] = sort_code
    # the order of the ids is neither that of the issues nor its reverse
    assert [places[id] for id in sorted(places)] == [3, 1, 2]

    rows = _rows(client, world['creator'])

    assert [places[story.id] for story in rows] == [1, 2, 3]


def test_issues_come_by_publication_date(world, client):
    """With no sort chosen the issues come by their publication date."""
    name = _credit(world, 'S. Writer').creator
    years = {}
    for year in (1980, 1960, 1970):
        issue_id = _issue_credit(world, name).issue_id
        Issue.objects.filter(id=issue_id).update(
            publication_date=str(year), key_date='%d-00-00' % year)
        years[issue_id] = year
    # the order of the ids is neither that of the dates nor its reverse
    assert [years[id] for id in sorted(years)] == [1980, 1960, 1970]

    rows = _rows(client, world['creator'], ISSUE_LINK)

    assert [years[issue.id] for issue in rows] == [1960, 1970, 1980]


def test_only_names_in_the_script_of_its_official_name(world, client):
    """
    A name in another script than the official name of its creator gets
    no note and stays out, even when that script is the one of the
    official name of another creator.
    """
    other_script = Script.objects.get_or_create(
        code='Qabx', defaults={'number': 949, 'name': 'Test Script E'})[0]
    _other_creator('Writer Name E', other_script)
    latin = _credit(world, 'S. Writer')
    script = _credit(world, 'Some Writer E', script=other_script)
    third = _other_creator('Third Writer', world['script'])
    third_script = _credit(dict(world, creator=third), 'Third Writer E',
                           script=other_script)

    assert _listed(client, world['creator']) == {latin.story}
    assert _links(client, third) == ([], [])
    shown = [credit for credit in (latin, script, third_script)
             if NOTE in credit.creator.display_credit(credit, compare=True)]
    assert shown == [latin]


@pytest.mark.parametrize('name', LISTS)
def test_a_deleted_creator_has_no_list(world, client, name):
    """
    The list of a deleted creator leads to its change history, as the
    page of a deleted creator does on the site.
    """
    creator = world['creator']
    _issue_credit(world, _credit(world, 'S. Writer').creator)
    address = reverse(name, args=[creator.id])
    assert len(client.get(address).context['table'].rows) == 1
    Creator.objects.filter(id=creator.id).update(deleted=True)
    history = reverse('change_history',
                      kwargs={'model_name': 'creator', 'id': creator.id})

    response = client.get(address)

    assert response.status_code == 302 and response['Location'] == history
    page = client.get(reverse('show_creator', args=[creator.id]))
    assert page.status_code == 302 and page['Location'] == history


def test_a_signed_credit_stays_in_the_list(world, client):
    """
    A credit under another name, not credited, with the signed box stays
    in the list, with a signature record, a "signed as" text or neither:
    the compare page shows the note for each of them.
    """
    signature = CreatorSignature.objects.create(
        name='S. Writer', creator=world['creator'], notes='')
    credits = [
        _credit(world, 'S. Writer', is_signed=True, signature=signature),
        _credit(world, 'Writer S.', is_signed=True, signed_as='Writer'),
        _credit(world, 'W. Writer', is_signed=True),
        _credit(world, 'Some W.'),
    ]

    listed = _listed(client, world['creator'])

    expected = {credit.story for credit in credits}
    assert listed == expected
    shown = {credit.story for credit in credits
             if NOTE in credit.creator.display_credit(credit, compare=True)}
    assert shown == expected


@pytest.mark.parametrize('name, item', [
    ('creator_sequences_to_clarify', 'sequence'),
    ('creator_edited_issues_to_clarify', 'issue')])
def test_heading_and_title_of_a_list(world, client, name, item):
    """
    The heading and the browser title of each list name its credits as
    the note does, a non-official name without the credited flag, and
    say that they are to be clarified, as issue #574 asks.
    """
    _issue_credit(world, _credit(world, 'S. Writer').creator)
    heading = 'with non-official name credits to clarify for creator ' \
              'Some Writer'

    page = client.get(reverse(name, args=[world['creator'].id]))

    page = page.content.decode()
    title = re.search(r'<title>(.*?)</title>', page, re.S).group(1)
    assert ' '.join(title.split()) == 'GCD :: ' + heading
    text = ' '.join(re.sub(r'<[^>]*>', ' ', page).split())
    assert '1 to 1 of 1 %s %s' % (item, heading) in text


@pytest.mark.parametrize('name', LISTS)
def test_a_list_shows_the_sortable_table_of_the_site(world, client, name):
    """
    Each list shows its rows in the sortable table of the site's other
    lists (gcd/bits/tw_sortable_table.html): the heading row with a sort
    link on each column and the body of the listing, not the plain table
    of django_tables2.
    """
    _issue_credit(world, _credit(world, 'S. Writer').creator)

    page = client.get(reverse(name, args=[world['creator'].id]))

    page = ' '.join(page.content.decode().split())
    assert '<thead class="sortable_heading md:sticky">' in page
    assert '<tbody class="sortable_listing align-top">' in page
    sort = re.findall(r'<th class="px-1"> <a class="visited:text-link-gcd" '
                      r'href="\?sort=\w+">', page)
    assert len(sort) > 1
