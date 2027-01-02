"""The queue of pending covers reads the covers of its page together.

The page shows up to 50 uploads. Each one shows the image, the kind of
the upload, the name of the issue, the publisher and year, the indexer
and, once an editor took it, the reviewer. The queries of the page must
not grow with the number of uploads.
"""

import re
from html import unescape

import pytest
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Publisher, Series
from apps.gcd.models.issue import (
    INDEXED, CodeNumberType, PublisherCodeNumber)
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    CTYPES, Changeset, CoverRevision, IssueRevision)


pytestmark = pytest.mark.django_db


@pytest.fixture
def make_user(any_country):
    """A function making a user with an indexer profile and permissions."""
    def make(name, *codenames):
        user = User.objects.create_user(name, first_name='Some',
                                        last_name=name)
        Indexer.objects.create(user=user, country=any_country)
        user.user_permissions.set(Permission.objects.filter(
            codename__in=codenames, content_type__app_label='indexer'))
        return user
    return make


@pytest.fixture
def people(make_user):
    """The indexer who uploads, two editors and an indexer who looks."""
    return {
        'uploader': make_user('Uploader', 'can_reserve', 'can_approve'),
        'reviewer': make_user('Reviewer', 'can_reserve', 'can_approve'),
        'editor': make_user('Editor', 'can_reserve', 'can_approve'),
        'visitor': make_user('Visitor', 'can_reserve'),
    }


@pytest.fixture
def any_series(any_country, any_language):
    """A comics series; the queue shows its name, publisher and year."""
    publisher = Publisher.objects.create(
        name='Queue Publisher', country=any_country, year_began=1950)
    return Series.objects.create(
        name='Queue Series', sort_name='Queue Series', year_began=1951,
        publisher=publisher, country=any_country, language=any_language,
        is_comics_publication=True)


@pytest.fixture
def upload(people, any_series):
    """
    A function that uploads one cover for an issue, as the upload page
    saves it. replaces is the cover to replace or to delete.
    """
    def make(issue, replaces=None, state=states.PENDING, new_variant=False,
             **fields):
        previous = None
        if replaces:
            approved = Changeset.objects.create(
                state=states.APPROVED, change_type=CTYPES['cover'],
                indexer=people['uploader'], approver=people['reviewer'])
            previous = CoverRevision.objects.create(
                changeset=approved, issue=issue, cover=replaces,
                committed=True)
        taken = state in (states.REVIEWING, states.DISCUSSED)
        changeset = Changeset.objects.create(
            state=state, change_type=CTYPES['cover'],
            indexer=people['uploader'],
            approver=people['reviewer'] if taken else None)
        if new_variant:
            IssueRevision.objects.create(
                changeset=changeset, series=any_series, number=issue.number,
                variant_of=issue, variant_name='New Variant')
        return CoverRevision.objects.create(
            changeset=changeset, issue=issue, cover=replaces,
            previous_revision=previous, **fields)
    return make


@pytest.fixture
def make_issue(any_series):
    """
    A function making an issue of the series: codes are the numbers of
    its active publisher codes, covers says how many covers it has.
    """
    code_type = CodeNumberType.objects.get_or_create(
        id=1, defaults={'name': 'Publisher Code'})[0]

    def make(number, codes=(), covers=0, **fields):
        issue = Issue.objects.create(
            **{'series': any_series, 'number': number,
               'sort_code': Issue.objects.count(), **fields})
        for code in codes:
            PublisherCodeNumber.objects.create(
                issue=issue, number=code, number_type=code_type)
        for position in range(covers):
            Cover.objects.create(issue=issue, position=position)
        return issue
    return make


@pytest.fixture
def make_uploads(make_issue, upload, any_series, any_country, any_language):
    """
    A function making one upload of each kind, for issues of each kind,
    that returns the kind and the name that the queue must show for each.
    """
    text_series = Series.objects.create(
        name='Queue Text Series', sort_name='Queue Text Series',
        year_began=1952, publisher=any_series.publisher,
        country=any_country, language=any_language,
        is_comics_publication=False)
    other_type = CodeNumberType.objects.get_or_create(
        id=2, defaults={'name': 'Other Code'})[0]

    def make():
        expected = {}

        def expect(revision, kind, name):
            expected[revision.changeset_id] = (kind, name)

        # the name shows the publisher code, not a code of another type
        one_code = make_issue('1', codes=['ABC-1'])
        PublisherCodeNumber.objects.create(
            issue=one_code, number='XYZ-1', number_type=other_type)
        expect(upload(one_code), '[ADDED]', 'Queue Series #1 (ABC-1)')
        two_codes = make_issue('2', codes=['ABC-2', 'ABC-3'], covers=1)
        expect(upload(two_codes, state=states.REVIEWING),
               '[ADDITIONAL]', 'Queue Series #2')
        deleted_code = make_issue('3', codes=['ABC-4'])
        deleted_code.code_number.update(deleted=True)
        Cover.objects.create(issue=deleted_code, deleted=True)
        expect(upload(deleted_code), '[ADDED]', 'Queue Series #3')

        base = make_issue('4', covers=1)
        expect(upload(base, new_variant=True), '[VARIANT]',
               'Queue Series #4')
        named = make_issue('4', codes=['ABC-5'], variant_of=base,
                           variant_name='Newsstand', variant_cover_status=3)
        expect(upload(named, state=states.DISCUSSED), '[ADDED]',
               'Queue Series #4 [Newsstand] (ABC-5)')
        # a variant with the image of its base shows the covers of the base
        same_image = make_issue('4', variant_of=base,
                                variant_cover_status=1)
        expect(upload(same_image), '[ADDITIONAL]',
               'Queue Series #4 [unnamed variant]')

        replaced = make_issue('5', covers=1)
        expect(upload(replaced, replaces=replaced.cover_set.get(),
                      is_replacement=True),
               '[SUGGESTED REPLACEMENT]', 'Queue Series #5')
        marked = make_issue('6', covers=1)
        marked.cover_set.update(marked=True)
        expect(upload(marked, replaces=marked.cover_set.get(),
                      is_replacement=True),
               '[REPLACEMENT]', 'Queue Series #6')
        removed = make_issue('7', covers=2)
        expect(upload(removed, replaces=removed.cover_set.first(),
                      deleted=True),
               '[DELETED]', 'Queue Series #7')

        # only an indexed issue of such a series can have a cover
        text_issue = make_issue('8', series=text_series, covers=1,
                                is_indexed=INDEXED['skeleton'])
        expect(upload(text_issue), '[ADDED]', 'Queue Text Series #8')
        return expected
    return make


def _open_queue(client, user):
    """The HTML of the queue as the user sees it, and its queries."""
    client.force_login(user)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('pending_covers'))
    assert response.status_code == 200
    return response.content.decode(), queries


def _shown_uploads(html):
    """The visible text of each upload of the page, by changeset id."""
    shown = {}
    link = r'<a href="/changeset/(\d+)/compare/">'
    parts = re.split(link, html)
    for changeset_id, part in zip(parts[1::2], parts[2::2]):
        text = unescape(re.sub(r'<[^>]*>', ' ', part))
        shown[int(changeset_id)] = ' '.join(text.split())
    return shown


@pytest.mark.parametrize('viewer', ['editor', 'uploader', 'visitor'])
def test_queries_do_not_grow_with_the_uploads(client, people, make_uploads,
                                              viewer):
    """Three times the uploads of every kind take the same queries."""
    make_uploads()
    # the first request of a process also fills the caches of the site
    _open_queue(client, people[viewer])
    few_html, few = _open_queue(client, people[viewer])
    make_uploads()
    make_uploads()
    many_html, many = _open_queue(client, people[viewer])

    assert len(_shown_uploads(few_html)) == 10
    assert len(_shown_uploads(many_html)) == 30
    assert len(many) == len(few)


def test_each_upload_shows_its_kind_and_issue(client, people, make_uploads):
    """Every upload shows its own kind, issue name, publisher and year."""
    expected = make_uploads()
    expected.update(make_uploads())

    shown = _shown_uploads(_open_queue(client, people['editor'])[0])

    assert set(shown) == set(expected)
    for changeset_id, (kind, name) in expected.items():
        year = 1952 if 'Text' in name else 1951
        assert shown[changeset_id].startswith(
            '%s %s (Queue Publisher, %d) ' % (kind, name, year))


def test_only_a_taken_upload_names_its_reviewer(client, people, make_issue,
                                                upload):
    """An upload under review names the editor, a free one has a button."""
    free = upload(make_issue('1'))
    taken = upload(make_issue('2'), state=states.REVIEWING)

    shown = _shown_uploads(_open_queue(client, people['editor'])[0])

    assert 'reviewed by Some Reviewer' in shown[taken.changeset_id]
    assert 'Assign' not in shown[taken.changeset_id]
    assert 'Some Uploader Assign' in shown[free.changeset_id]
    assert 'reviewed by' not in shown[free.changeset_id]
