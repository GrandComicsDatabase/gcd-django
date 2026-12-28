# -*- coding: utf-8 -*-
"""The series bonds of an issue that moves to another series (#283)."""

import datetime
import re

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.gcd.models import Issue, Series, SeriesBond, SeriesBondType
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision,
                            SeriesBondRevision)

pytestmark = pytest.mark.django_db

ENDS = pytest.mark.parametrize('end, other', [('origin', 'target'),
                                              ('target', 'origin')])


@pytest.fixture
def other_series(any_added_series):
    """A series with one issue, at the other end of the bonds."""
    series = Series.objects.create(
      name='Other Series', sort_name='Other Series', year_began=1960,
      country=any_added_series.country, language=any_added_series.language,
      publisher=any_added_series.publisher,
      publication_type=any_added_series.publication_type)
    Issue.objects.create(number='77', series=series, sort_code=5)
    series.set_first_last_issues()
    return series


@pytest.fixture
def reader(client, any_indexer):
    """A client logged in as an editor, who may change records."""
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    client.force_login(any_indexer)
    return client


def _bond(issue, end, other, other_series):
    """A bond with its approved change: one end on the issue, the other on
    the issue of the other series."""
    changeset = Changeset.objects.create(
      indexer=User.objects.get(username='indexer'), state=states.OPEN,
      change_type=CTYPES['series_bond'])
    revision = SeriesBondRevision.objects.create(
      changeset=changeset, notes='The note of the bond.',
      bond_type=SeriesBondType.objects.get(id=1),
      **{end: issue.series, '%s_issue' % end: issue,
         other: other_series,
         '%s_issue' % other: other_series.issue_set.get()})
    _approve(changeset)
    return SeriesBondRevision.objects.get(id=revision.id).series_bond


def _approve(changeset):
    """Approve an open change, as its approver does."""
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.state = states.REVIEWING
    changeset.approver = changeset.indexer
    changeset.save()
    Changeset.objects.get(id=changeset.id).approve(notes='')


def _move(issue, series, changeset):
    """Commit the move of the issue to the series."""
    revision = IssueRevision.clone(
      data_object=Issue.objects.get(id=issue.id), changeset=changeset)
    revision.series = series
    revision.save()
    revision.commit_to_display()


@ENDS
def test_api_gives_the_new_series_to_a_reader_with_the_old_answer(
        client, any_added_issue, any_added_series, any_editing_changeset,
        other_series, end, other):
    """The API answers a conditional request with the new series, and the
    list of the bonds modified since a time holds the bond."""
    bond = _bond(any_added_issue, end, other, other_series)
    long_ago = timezone.now() - datetime.timedelta(days=30)
    SeriesBond.objects.filter(id=bond.id).update(modified=long_ago)
    url = reverse('api-v2-series-bond-detail', kwargs={'pk': bond.id})
    client.defaults['HTTP_ACCEPT'] = 'application/json'
    old = client.get(url)
    assert old.json()[end]['id'] == any_added_issue.series_id
    known = [{'HTTP_IF_NONE_MATCH': old['ETag']},
             {'HTTP_IF_MODIFIED_SINCE': old['Last-Modified']}]
    assert [client.get(url, **header).status_code
            for header in known] == [304, 304]
    since = {'modified__gt': (long_ago + datetime.timedelta(days=1))
             .isoformat()}
    bonds = reverse('api-v2-series-bond-list')
    assert client.get(bonds, since).json()['results'] == []

    _move(any_added_issue, any_added_series, any_editing_changeset)

    for header in known:
        answer = client.get(url, **header)
        assert answer.status_code == 200
        assert answer.json()[end]['id'] == any_added_series.id
        assert answer.json()[other]['id'] == other_series.id
    assert [row['id'] for row in
            client.get(bonds, since).json()['results']] == [bond.id]


@ENDS
@pytest.mark.parametrize('state', states.ACTIVE)
def test_open_bond_change_does_not_bring_the_old_series_back(
        any_added_issue, any_added_series, any_editing_changeset, any_indexer,
        other_series, end, other, state):
    """A change of the bond, not yet approved while its issue moves (in
    edit, submitted, discussed or in review), is approved after the move:
    the change and the bond have the new series. The approved change from
    before the move keeps the old one, as history."""
    old_series = any_added_issue.series
    bond = _bond(any_added_issue, end, other, other_series)
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=state,
      change_type=CTYPES['series_bond'])
    revision = SeriesBondRevision.objects.clone_revision(
      bond, changeset=changeset)
    revision.notes = 'A better note.'
    revision.save()
    _move(any_added_issue, any_added_series, any_editing_changeset)

    # the approver reads the new series in the open change
    revision = SeriesBondRevision.objects.get(id=revision.id)
    assert getattr(revision, end) == any_added_series
    assert getattr(revision, other) == other_series

    # the lock that reserving the bond takes
    changeset.revision_locks.create(locked_object=bond)
    _approve(changeset)

    bond = SeriesBond.objects.get(id=bond.id)
    first = bond.revisions.earliest('created')
    assert getattr(first, end) == old_series
    assert bond.notes == 'A better note.'
    assert getattr(bond, end) == any_added_series
    assert getattr(bond, other) == other_series


def test_new_bond_approved_after_the_move_has_the_new_series(
        any_added_issue, any_added_series, any_editing_changeset, any_indexer,
        other_series):
    """A new bond waits for its approval while its issue moves; an end
    without an issue keeps its series."""
    changeset = Changeset.objects.create(
      indexer=any_indexer, state=states.OPEN,
      change_type=CTYPES['series_bond'])
    revision = SeriesBondRevision.objects.create(
      changeset=changeset, bond_type=SeriesBondType.objects.get(id=1),
      origin=any_added_issue.series, origin_issue=any_added_issue,
      target=other_series)
    _move(any_added_issue, any_added_series, any_editing_changeset)

    _approve(changeset)

    bond = SeriesBondRevision.objects.get(id=revision.id).series_bond
    assert (bond.origin, bond.target) == (any_added_series, other_series)
    assert (bond.origin_issue, bond.target_issue) == (any_added_issue, None)


@ENDS
def test_pages_show_a_bond_inside_one_series_once(
        reader, any_added_issue, any_editing_changeset, other_series, end,
        other):
    """An issue moves into the series at the other end of its bond: the
    series page, its bonds to edit and its history show the bond once."""
    old_series = any_added_issue.series
    _bond(any_added_issue, end, other, other_series)

    _move(any_added_issue, other_series, any_editing_changeset)

    pages = {}
    for series in (old_series, other_series):
        page = reader.get(reverse('show_series',
                                  kwargs={'series_id': series.id}))
        edit = reader.get(reverse('edit_series_bonds',
                                  kwargs={'series_id': series.id}))
        history = reader.get(reverse('change_history', kwargs={
          'model_name': 'series', 'id': series.id}))
        pages[series] = [
          re.findall(r'<li> (numbering continues .*?)(?=<dl)',
                     page.content.decode(), re.S),
          edit.content.decode().count('value="Edit"'),
          history.content.decode().count(' continues at ')]
    assert pages[old_series] == [[], 0, 0]
    lines, edits, histories = pages[other_series]
    assert (len(lines), edits, histories) == (1, 1, 1)
    # the direction stays: from the origin issue to the target issue
    numbers = {end: any_added_issue.number, other: '77'}
    text = re.sub(r'<.*?>', '', lines[0])
    assert re.match(r'numbering continues (with #%s )?from .*#%s' % (
      numbers['target'], numbers['origin']), text)

    # the daily changes leave out this user, so the user has to exist
    User.objects.get_or_create(username=settings.ANON_USER_NAME)
    # the daily changes link the new series at both ends of the bond
    daily = reader.get(reverse('changes_today')).content.decode()
    row = daily.split('Numbering From')[1].split('</table>')[0]
    assert row.count('href="%s"' % other_series.get_absolute_url()) == 2
    assert old_series.get_absolute_url() not in row


@ENDS
def test_bonds_to_edit_list_a_bond_inside_one_series_once(
        reader, any_added_issue, any_added_series, any_editing_changeset,
        other_series, end, other):
    """A series has a bond to itself and a bond to another series: the
    page to edit its bonds lists each of the two once."""
    inside = _bond(any_added_issue, end, other, other_series)
    _move(any_added_issue, other_series, any_editing_changeset)
    outside = SeriesBond.objects.create(
      origin=other_series, target=any_added_series,
      bond_type=SeriesBondType.objects.get(id=1))

    page = reader.get(reverse('edit_series_bonds',
                              kwargs={'series_id': other_series.id}))

    text = page.content.decode()
    links = [reverse('reserve_revision', kwargs={
      'model_name': 'series_bond', 'id': bond.id})
             for bond in (inside, outside)]
    assert [text.count('action="%s"' % link) for link in links] == [1, 1]
    assert text.count('value="Edit"') == 2


def test_queries_of_a_move_do_not_grow_with_the_bonds(
        any_added_issue, any_added_series, any_indexer, other_series):
    """The move of an issue with five bonds runs the queries of the move
    with one."""
    def queries(series):
        changeset = Changeset.objects.create(
          indexer=any_indexer, state=states.OPEN,
          change_type=CTYPES['issue'])
        with CaptureQueriesContext(connection) as context:
            _move(any_added_issue, series, changeset)
        changeset.state = states.APPROVED
        changeset.save()
        return len([query for query in context.captured_queries
                    if 'series_bond' in query['sql']])

    first_series = any_added_issue.series
    _bond(any_added_issue, 'origin', 'target', other_series)
    one = queries(any_added_series)
    for end, other in [('origin', 'target'), ('target', 'origin')] * 2:
        _bond(Issue.objects.get(id=any_added_issue.id), end, other,
              other_series)

    assert queries(first_series) == one > 0
    assert SeriesBond.objects.filter(origin=first_series).count() == 3
    assert SeriesBond.objects.filter(target=first_series).count() == 2
