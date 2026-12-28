# -*- coding: utf-8 -*-
"""Tests of the queries of the page of a creator.

The page lists the non-comic works of the creator, each with its type,
role and years, its art influences and relations, each with the name
and the birth year of the other creator, its other names with their
type, its signatures, schools, degrees and memberships, and its awards
and the awards of the issues and stories it worked on. It loads them
with the lists, so its number of queries does not grow with the rows.
"""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.gcd.models import CreditType, Issue, Publisher, Series, \
                            Story, StoryCredit, StoryType
from apps.gcd.models.award import Award, ReceivedAward
from apps.gcd.models.creator import Creator, CreatorArtInfluence, \
                                    CreatorDegree, CreatorMembership, \
                                    CreatorNameDetail, CreatorRelation, \
                                    CreatorSchool, CreatorSignature, \
                                    CreatorNonComicWork, Degree, \
                                    MembershipType, NameType, \
                                    NonComicWorkRole, NonComicWorkType, \
                                    NonComicWorkYear, RelationType, School
from apps.gcd.models.image import Image, ImageType
from apps.stddata.models import Country, Date, Language, Script

NAME = 'Query Count Person'


@pytest.fixture
def creator(db):
    """A creator with its official name, and no non-comic works yet."""
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name=NAME, sort_name=NAME,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    CreatorNameDetail.objects.create(name=NAME, creator=creator,
                                     in_script=script, is_official_name=True)
    return creator


def _non_comic_work(creator, number):
    """Add a work of the creator, with its own type, role and two years."""
    work = CreatorNonComicWork.objects.create(
        creator=creator,
        publication_title='Test Publication %d' % number,
        work_type=NonComicWorkType.objects.create(
            type='Test Type %d' % number),
        work_role=NonComicWorkRole.objects.create(
            role_name='Test Role %d' % number))
    NonComicWorkYear.objects.create(non_comic_work=work,
                                    work_year=1960 + number)
    NonComicWorkYear.objects.create(non_comic_work=work,
                                    work_year=1980 + number,
                                    work_year_uncertain=True)
    return work


def _queries(client, creator, works):
    """Return the number of queries of the page, which lists the works."""
    with CaptureQueriesContext(connection) as context:
        response = client.get('/creator/%d/' % creator.id)
    assert response.status_code == 200
    page = response.content.decode()
    for number in range(1, works + 1):
        assert 'Test Publication %d' % number in page
        assert '(Test Type %d)' % number in page
        assert 'Test Role %d' % number in page
        assert 'Years:</strong> %d; %d?' % (1960 + number,
                                            1980 + number) in page
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_non_comic_works(client, creator):
    """The page with 5 non-comic works runs the queries of the page with 1."""
    _non_comic_work(creator, 1)
    # the first page also fills the caches of the site
    _queries(client, creator, 1)
    one_work = _queries(client, creator, 1)
    for number in range(2, 6):
        _non_comic_work(creator, number)

    five_works = _queries(client, creator, 5)

    assert five_works == one_work


def test_years_of_a_non_comic_work_are_listed_in_year_order(client, creator):
    """Years entered latest first are still listed from the earliest."""
    work = CreatorNonComicWork.objects.create(
        creator=creator, publication_title='Test Publication Order',
        work_type=NonComicWorkType.objects.create(type='Test Type'))
    for year in (1990, 1970, 1971, 1972):
        NonComicWorkYear.objects.create(non_comic_work=work, work_year=year)

    response = client.get('/creator/%d/' % creator.id)

    assert response.status_code == 200
    assert 'Years:</strong> 1970 - 1972; 1990' in response.content.decode()


def _other_creator(label, number):
    """Add another creator, named by label and number, born in 1940+number."""
    name = '%s %d' % (label, number)
    return Creator.objects.create(
        gcd_official_name=name, sort_name=name,
        birth_date=Date.objects.create(year=str(1940 + number)),
        death_date=Date.objects.create())


def _influence_queries(client, creator, label, influences):
    """
    Return the number of queries of the page of creator, which lists the
    other creators named by label, each with "(b. YEAR)" after its name.
    """
    with CaptureQueriesContext(connection) as context:
        response = client.get('/creator/%d/' % creator.id)
    assert response.status_code == 200
    page = response.content.decode()
    for number in range(1, influences + 1):
        assert '%s %d (b. %d)' % (label, number, 1940 + number) in page
    return len(context.captured_queries)


def test_queries_do_not_grow_with_the_creators_stating_an_influence(
        client, creator):
    """
    The page lists the creators that state the creator as an influence.
    With 5 of them it runs the queries of the page with 1.
    """
    label = 'Influenced Person'
    CreatorArtInfluence.objects.create(
        creator=_other_creator(label, 1), influence_link=creator)
    # the first page also fills the caches of the site
    _influence_queries(client, creator, label, 1)
    one_influence = _influence_queries(client, creator, label, 1)
    for number in range(2, 6):
        CreatorArtInfluence.objects.create(
            creator=_other_creator(label, number), influence_link=creator)

    five_influences = _influence_queries(client, creator, label, 5)

    assert five_influences == one_influence


def test_queries_do_not_grow_with_the_linked_stated_influences(
        client, creator):
    """
    The page lists the influences the creator states, linked to their
    creators. With 5 of them it runs the queries of the page with 1.
    """
    label = 'Influence Person'
    CreatorArtInfluence.objects.create(
        creator=creator, influence_link=_other_creator(label, 1))
    # the first page also fills the caches of the site
    _influence_queries(client, creator, label, 1)
    one_influence = _influence_queries(client, creator, label, 1)
    for number in range(2, 6):
        CreatorArtInfluence.objects.create(
            creator=creator, influence_link=_other_creator(label, number))

    five_influences = _influence_queries(client, creator, label, 5)

    assert five_influences == one_influence


def _relation(creator, number):
    """
    Relate creator to another creator, as a studio with an employee that
    works under one of its names. Return the text of the row.
    """
    # 2 is a studio relation type: the row also lists the names used
    relation_type = RelationType.objects.get_or_create(
        id=2, defaults={'type': 'Test Employee Of',
                        'reverse_type': 'Test Employer Of'})[0]
    other = _other_creator('Related Person', number)
    relation = CreatorRelation.objects.create(
        from_creator=other, to_creator=creator, relation_type=relation_type)
    name = CreatorNameDetail.objects.create(
        name='Studio Name %d' % number, creator=creator,
        in_script_id=Script.LATIN_PK)
    relation.creator_name.add(name)
    return '%s (b. %d)</a> using the name: %s' % (
        other.gcd_official_name, 1940 + number, name.name)


def _relation_from(creator, number):
    """
    Relate creator to another creator, with creator as the first of the
    two, in a relation type that lists no names. Return the row text.
    """
    relation_type = RelationType.objects.get_or_create(
        id=5, defaults={'type': 'Test Child Of',
                        'reverse_type': 'Test Parent Of'})[0]
    other = _other_creator('Relation Target', number)
    CreatorRelation.objects.create(
        from_creator=creator, to_creator=other, relation_type=relation_type)
    return '%s</a> - <a href="/creator/%d/"> %s (b. %d)</a>' % (
        relation_type.type, other.id, other.gcd_official_name, 1940 + number)


def _other_name(creator, number):
    """Add another name of creator, with its type. Return the row text."""
    name_type = NameType.objects.create(type='Test Name Type %d' % number)
    CreatorNameDetail.objects.create(
        name='Other Name %d' % number, creator=creator, type=name_type,
        in_script_id=Script.LATIN_PK)
    return '<strong>Type</strong>: %s<br>' % name_type.type


def _signature(creator, number):
    """Add a signature without a scan to creator. Return the row text."""
    signature = CreatorSignature.objects.create(
        creator=creator, name='Test Signature %d' % number)
    return '%s</a> [generic]' % signature.name


def _school(creator, number):
    """Add a school creator went to. Return the row text."""
    school = School.objects.create(school_name='Test School %d' % number)
    CreatorSchool.objects.create(creator=creator, school=school,
                                 school_year_began=1950 + number,
                                 school_year_ended=1954 + number)
    return '%s</a> %d to %d' % (school.school_name, 1950 + number,
                                1954 + number)


def _degree(creator, number):
    """Add a degree of creator from a school. Return the row text."""
    school = School.objects.create(school_name='Degree School %d' % number)
    degree = Degree.objects.create(degree_name='Test Degree %d' % number)
    CreatorDegree.objects.create(creator=creator, school=school,
                                 degree=degree, degree_year=1960 + number)
    return '%s, %s</a> in %d' % (degree.degree_name, school.school_name,
                                 1960 + number)


def _membership(creator, number):
    """Add a membership of creator, with its type. Return the row text."""
    membership_type = MembershipType.objects.create(
        type='Test Membership Type %d' % number)
    membership = CreatorMembership.objects.create(
        creator=creator, membership_type=membership_type,
        organization_name='Test Organization %d' % number)
    return '%s</a> <strong>Type</strong>: %s' % (
        membership.organization_name, membership_type.type)


def _received_award(recipient, number):
    """
    Give recipient an award of its own, and return the text of the award
    on the creator page.
    """
    received = ReceivedAward.objects.create(
        recipient=recipient,
        award=Award.objects.create(name='Test Award %d' % number),
        award_name='Test Received Award %d' % number,
        award_year=1980 + number)
    return '%s</a> - <a href="%s">%s</a>' % (
        received.award.name, received.get_absolute_url(),
        received.award_name)


def _award(creator, number):
    """Give the creator an award, and return its text on the page."""
    return _received_award(creator, number)


def _credited_story(creator, number):
    """
    Add an issue, in its own series, with a comic story credited to the
    official name of the creator, and return the story.
    """
    country = Country.objects.get_or_create(
        code='xq', defaults={'name': 'Test Award Country'})[0]
    language = Language.objects.get_or_create(
        code='xqa', defaults={'name': 'Test Award Language'})[0]
    publisher = Publisher.objects.create(
        name='Test Award Publisher %d' % number, country=country,
        year_began=2001)
    series = Series.objects.create(
        name='Test Award Series %d' % number,
        sort_name='Test Award Series %d' % number, year_began=2000 + number,
        publisher=publisher, country=country, language=language)
    issue = Issue.objects.create(series=series, number=str(number),
                                 sort_code=number)
    # type 19 is a comic story
    story = Story.objects.create(
        issue=issue, sequence_number=0, title='Test Story %d' % number,
        type=StoryType.objects.get_or_create(
            id=19, defaults={'name': 'Test Comic Story',
                             'sort_code': 99019})[0])
    StoryCredit.objects.create(
        story=story, creator=creator.active_names().get(
            is_official_name=True),
        credit_type=CreditType.objects.get_or_create(
            id=1, defaults={'name': 'Test Script', 'sort_code': 99001})[0])
    return story


def _issue_award(creator, number):
    """
    Give an issue the creator worked on an award, and return the text of
    the award and of the issue on the page.
    """
    issue = _credited_story(creator, number).issue
    return '%s<br> <a href="%s">%s</a>' % (
        _received_award(issue, number), issue.get_absolute_url(), issue)


def _story_award(creator, number):
    """
    Give a story the creator worked on an award, and return the text of
    the award and of the story on the page.
    """
    story = _credited_story(creator, number)
    return '%s<br> <a href="%s">%s</a>' % (
        _received_award(story, number), story.get_absolute_url(), story)


def _list_queries(client, creator, rows):
    """
    Return the number of queries of the page of creator, after checking
    that the page shows the text of each row, with the spaces and line
    breaks between the tags taken as one space.
    """
    with CaptureQueriesContext(connection) as context:
        response = client.get('/creator/%d/' % creator.id)
    assert response.status_code == 200
    page = ' '.join(response.content.decode().split())
    for row in rows:
        assert row in page
    return len(context.captured_queries)


@pytest.mark.parametrize('add_row', [_relation, _relation_from,
                                     _other_name, _signature, _school,
                                     _degree, _membership, _award,
                                     _issue_award, _story_award])
def test_queries_do_not_grow_with_the_rows_of_a_list(
        client, creator, add_row):
    """
    The page with 5 rows in one of its lists runs the queries of the page
    with 1 row in that list.
    """
    rows = [add_row(creator, 1)]
    # the first page also fills the caches of the site
    _list_queries(client, creator, rows)
    one_row = _list_queries(client, creator, rows)
    rows += [add_row(creator, number) for number in range(2, 6)]

    five_rows = _list_queries(client, creator, rows)

    assert five_rows == one_row


def test_each_list_is_read_once(client, creator):
    """
    The page reads each of its lists from the database once, also when
    the template looks at a list before it shows its rows.
    """
    rows = [add_row(creator, 1) for add_row in (
        _relation, _other_name, _signature, _school, _degree, _membership,
        _award, _issue_award, _story_award)]
    _non_comic_work(creator, 1)
    CreatorArtInfluence.objects.create(
        creator=_other_creator('Influenced Person', 1),
        influence_link=creator)
    CreatorArtInfluence.objects.create(
        creator=creator, influence_link=_other_creator('Influence Person', 1))

    with CaptureQueriesContext(connection) as context:
        response = client.get('/creator/%d/' % creator.id)

    assert response.status_code == 200
    page = ' '.join(response.content.decode().split())
    for row in rows:
        assert row in page
    sqls = [query['sql'] for query in context.captured_queries]
    # the two lists of art influences read the same table, once each,
    # and so do the three lists of awards
    for table, reads in (('gcd_creator_art_influence', 2),
                         ('gcd_received_award', 3),
                         ('gcd_creator_relation', 1),
                         ('gcd_creator_signature', 1),
                         ('gcd_creator_school', 1),
                         ('gcd_creator_degree', 1),
                         ('gcd_creator_membership', 1),
                         ('gcd_creator_non_comic_work', 1)):
        assert len([sql for sql in sqls
                    if 'FROM `%s`' % table in sql]) == reads, table


def test_signature_shows_its_scan(creator):
    """
    A signature of the creator page shows its scan, not a deleted scan
    or an image of another type.
    """
    signature = CreatorSignature.objects.create(
        creator=creator, name='Test Signature With Scan')
    content_type = ContentType.objects.get_for_model(CreatorSignature)
    # type 7 is the scan of a signature
    scan_type = ImageType.objects.get_or_create(
        id=7, defaults={'name': 'Test Signature Scan',
                        'description': 'Test'})[0]
    Image.objects.create(content_type=content_type, object_id=signature.id,
                         type=scan_type, deleted=True)
    Image.objects.create(
        content_type=content_type, object_id=signature.id,
        type=ImageType.objects.create(name='Test Other Image',
                                      description='Test'))
    scan = Image.objects.create(content_type=content_type,
                                object_id=signature.id, type=scan_type)

    [listed] = creator.active_signatures()

    assert listed.signature == scan
