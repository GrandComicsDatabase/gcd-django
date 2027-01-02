"""
The page of the reservation sweep lists the released changes that come
from an ongoing reservation, so that the coordinators see which series
and indexers let them run out.
"""
from datetime import timedelta

import pytest

from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import timezone

from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (Changeset, CTYPES, IssueRevision,
                            OngoingReservation, RevisionLock,
                            SeriesRevision)


pytestmark = pytest.mark.django_db

HEADING = 'Changes from ongoing reservations'


def _old_change(indexer, display_obj, revision_class, change_type, weeks):
    """
    An unchanged open change of this object by this indexer, made and
    last saved these weeks ago, as a reservation makes it.
    """
    changeset = Changeset.objects.create(
      change_type=CTYPES[change_type], indexer=indexer, state=states.OPEN)
    changeset.comments.create(commenter=indexer, text='',
                              old_state=states.UNRESERVED,
                              new_state=states.OPEN)
    RevisionLock.objects.create(locked_object=display_obj,
                                changeset=changeset)
    revision_class.clone(display_obj, changeset=changeset)
    then = timezone.now() - timedelta(weeks=weeks)
    Changeset.objects.filter(id=changeset.id).update(created=then)
    revision_class.objects.filter(changeset=changeset).update(
      created=then, modified=then)
    changeset.refresh_from_db()
    return changeset


def _old_issue_change(indexer, issue):
    """An issue change left alone past the time of an ongoing one."""
    return _old_change(indexer, issue, IssueRevision, 'issue',
                       settings.RESERVE_ISSUE_INITIAL_WEEKS + 4)


def _other_indexer(country):
    """An indexer who does not hold the ongoing reservation."""
    user = User.objects.create_user('other', password='other')
    Indexer.objects.create(user=user, country=country)
    return user


@pytest.fixture
def coordinator(any_country):
    """A reservation coordinator, who may run the sweeps."""
    user = User.objects.create_user('coordinator', password='coordinator')
    Indexer.objects.create(user=user, country=any_country)
    user.user_permissions.add(
      Permission.objects.get(codename='change_ongoingreservation'))
    return user


def _sweep(client, coordinator, url_name):
    """Run a sweep of old reservations, as a coordinator does."""
    client.force_login(coordinator)
    response = client.get(reverse(url_name))
    assert response.status_code == 200
    return response.content.decode()


def test_change_from_ongoing_reservation_is_listed(
  client, any_added_issue, any_indexer, coordinator):
    """
    The released change of the holder of the ongoing reservation is listed
    on top, with its compare page and its series.
    """
    series = any_added_issue.series
    OngoingReservation.objects.create(indexer=any_indexer, series=series)
    changeset = _old_issue_change(any_indexer, any_added_issue)

    text = _sweep(client, coordinator, 'clear_issues')

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert HEADING in text
    ongoing = text[text.index(HEADING):text.index('Changes submitted')]
    assert reverse('compare', kwargs={'id': changeset.id}) in ongoing
    assert series.get_absolute_url() in ongoing
    assert str(any_indexer.indexer) in ongoing


def test_change_of_another_indexer_is_not_listed(
  client, any_added_issue, any_indexer, coordinator, any_country):
    """A change by someone else in a series with an ongoing reservation."""
    OngoingReservation.objects.create(indexer=any_indexer,
                                      series=any_added_issue.series)
    changeset = _old_issue_change(_other_indexer(any_country),
                                  any_added_issue)

    text = _sweep(client, coordinator, 'clear_issues')

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert HEADING not in text


def test_change_of_an_issue_edited_before_is_not_listed(
  client, any_added_issue, any_indexer, coordinator):
    """
    The holder's change of an issue that had an edit after its addition
    does not come from the ongoing reservation.
    """
    OngoingReservation.objects.create(indexer=any_indexer,
                                      series=any_added_issue.series)
    earlier = Changeset.objects.create(change_type=CTYPES['issue'],
                                       indexer=any_indexer,
                                       state=states.APPROVED)
    IssueRevision.clone(any_added_issue, changeset=earlier)
    changeset = _old_issue_change(any_indexer, any_added_issue)

    text = _sweep(client, coordinator, 'clear_issues')

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert HEADING not in text


def test_change_of_the_series_is_not_listed(
  client, any_added_issue, any_indexer, coordinator):
    """The holder's change of the series itself is no issue change."""
    series = any_added_issue.series
    OngoingReservation.objects.create(indexer=any_indexer, series=series)
    changeset = _old_change(any_indexer, series, SeriesRevision, 'series',
                            weeks=2)

    text = _sweep(client, coordinator, 'clear_publisher_series')

    changeset.refresh_from_db()
    assert changeset.state == states.DISCARDED
    assert HEADING not in text
