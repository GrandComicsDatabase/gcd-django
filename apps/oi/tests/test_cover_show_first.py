# -*- coding: utf-8 -*-
"""
Editors choose which cover of an issue with two or more covers of its own
is shown first, from the page that edits the covers of the issue. The
choice applies where the covers of one issue are listed; galleries over
many issues keep their order.
"""
from datetime import datetime, timezone
from unittest import mock

import pytest

from django.contrib.auth.models import Permission, User
from django.db.models import Max
from django.urls import reverse

from apps.api.serializers import IssueSerializer, SeriesOverviewItemSerializer
from apps.api.views import SeriesOverviewList
from apps.gcd.models import Cover, Issue
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import Changeset, CoverRevision, CTYPES

OLD = datetime(2000, 1, 1, tzinfo=timezone.utc)


def _user(name, country, editor):
    """A logged-in user with an indexer profile, an editor if asked."""
    user = User.objects.create_user(name, password=name)
    Indexer.objects.create(user=user, country=country)
    if editor:
        user.user_permissions.add(Permission.objects.get(
          codename='can_approve', content_type__app_label='indexer'))
    return user


def _two_covers(issue):
    """Two covers of the issue, as uploaded, with an old modified time."""
    covers = [Cover.objects.create(issue=issue) for i in range(2)]
    Cover.objects.filter(issue=issue).update(modified=OLD)
    return covers


def _show_first(client, user, issue, cover_id):
    """Press "Show first" on the edit covers page of the issue."""
    client.force_login(user)
    return client.post(reverse('edit_covers', kwargs={'issue_id': issue.id}),
                       {'first': cover_id})


def _order(issue):
    """The ids of the covers of the issue, in the order they are shown."""
    return [cover.id for cover in issue.active_covers()]


def _order_by_part(query_set):
    """The ORDER BY part of the SQL of the query set."""
    return str(query_set.query).split('ORDER BY')[1]


@pytest.mark.django_db
def test_editor_shows_the_second_cover_first(client, any_added_issue,
                                             any_country):
    """The chosen cover comes first; the modified time stays."""
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)

    response = _show_first(client, editor, any_added_issue, second.id)

    assert response.status_code == 302
    assert response.url == reverse('edit_covers',
                                   kwargs={'issue_id': any_added_issue.id})
    assert _order(any_added_issue) == [second.id, first.id]
    assert list(Cover.objects.filter(issue=any_added_issue)
                             .values_list('modified', flat=True)) == [OLD, OLD]


@pytest.mark.django_db
def test_editor_choice_updates_issue_modified(client, any_added_issue,
                                              any_country):
    """The issue gets a new modified time; its covers keep theirs."""
    first, second = _two_covers(any_added_issue)
    Issue.objects.filter(id=any_added_issue.id).update(modified=OLD)
    editor = _user('editor', any_country, editor=True)
    save = Issue.save

    # another request changes the notes right before the save, to verify
    # that only the modified field is written
    def another_request_first(instance, *args, **kwargs):
        Issue.objects.filter(id=instance.id).update(notes='Their notes')
        return save(instance, *args, **kwargs)

    with mock.patch.object(Issue, 'save', autospec=True,
                           side_effect=another_request_first) as saved:
        _show_first(client, editor, any_added_issue, second.id)

    saved.assert_called_once_with(any_added_issue, update_fields=['modified'])
    issue = Issue.objects.get(id=any_added_issue.id)
    assert issue.modified != OLD
    assert issue.notes == 'Their notes'
    assert list(Cover.objects.filter(issue=any_added_issue)
                             .values_list('modified', flat=True)) == [OLD, OLD]


@pytest.mark.django_db
def test_cover_added_after_the_choice_comes_last(client, any_added_issue,
                                                 any_country):
    """A later upload goes last, and can itself be shown first."""
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)
    _show_first(client, editor, any_added_issue, second.id)

    third = Cover.objects.create(issue=any_added_issue)

    assert _order(any_added_issue) == [second.id, first.id, third.id]
    _show_first(client, editor, any_added_issue, third.id)
    assert _order(any_added_issue) == [third.id, second.id, first.id]


@pytest.mark.django_db
def test_issue_page_shows_the_chosen_cover_first(client, settings,
                                                 any_added_issue,
                                                 any_country):
    """The issue page puts the image of the chosen cover first."""
    settings.FAKE_IMAGES = False
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)
    _show_first(client, editor, any_added_issue, second.id)

    page = client.get(any_added_issue.get_absolute_url()).content.decode()

    assert page.index('/%d.jpg' % second.id) < page.index('/%d.jpg' % first.id)


@pytest.mark.django_db
def test_series_overview_shows_the_chosen_cover(client, settings,
                                                any_added_issue,
                                                any_country):
    """The series overview table, which loads the covers of its rows
    together, shows the chosen cover and not the first uploaded."""
    settings.FAKE_IMAGES = False
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)
    _show_first(client, editor, any_added_issue, second.id)

    page = client.get(reverse('series_overview', kwargs={
      'series_id': any_added_issue.series_id})).content.decode()

    assert page.index('/%d.jpg' % second.id) < page.index('/%d.jpg' % first.id)


@pytest.mark.django_db
def test_api_cover_of_the_issue_is_the_chosen_one(client, any_added_issue,
                                                  any_country):
    """The cover of an issue in API v1 is the cover shown first."""
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)
    _show_first(client, editor, any_added_issue, second.id)

    cover = IssueSerializer().get_cover(any_added_issue)

    assert cover.endswith('/w400/%d.jpg' % second.id)


@pytest.mark.django_db
def test_api_series_overview_cover_is_the_chosen_one(client, any_added_issue,
                                                     any_country):
    """The cover of an issue in the series overview of API v1 is the cover
    shown first."""
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)
    _show_first(client, editor, any_added_issue, second.id)
    view = SeriesOverviewList(
      kwargs={'series_id': any_added_issue.series_id})

    issue = view.get_queryset().get(id=any_added_issue.id)
    cover = SeriesOverviewItemSerializer().get_cover_url(issue)

    assert cover.endswith('/w400/%d.jpg' % second.id)


@pytest.mark.django_db
def test_variant_covers_still_come_after_the_covers_of_the_issue(
      client, any_added_issue, any_added_variant, any_country):
    """On the edit covers page the chosen order stays within the issue."""
    # a variant sorts after its issue, as with an upload; its cover is the
    # oldest, so a sort by position alone would put it before the first
    last = Issue.objects.filter(series=any_added_issue.series) \
                        .aggregate(last=Max('sort_code'))['last']
    Issue.objects.filter(id=any_added_variant.id).update(sort_code=last + 1)
    variant = Cover.objects.create(issue=any_added_variant)
    first, second = _two_covers(any_added_issue)
    editor = _user('editor', any_country, editor=True)
    _show_first(client, editor, any_added_issue, second.id)

    response = client.get(reverse('edit_covers',
                                  kwargs={'issue_id': any_added_issue.id}))

    shown = [cover[0].id for cover in response.context['covers']]
    assert shown == [second.id, first.id, variant.id]


@pytest.mark.django_db
def test_series_gallery_keeps_its_order(client, any_added_issue):
    """The gallery over many issues does not sort by position."""
    _two_covers(any_added_issue)

    response = client.get(reverse(
      'series_covers', kwargs={'series_id': any_added_issue.series.id}))

    assert 'position' not in _order_by_part(
      response.context['table'].data.data)


@pytest.mark.django_db
def test_default_order_of_covers_has_no_position(any_added_issue):
    """Queries over many issues without an order of their own, as the
    daily and monthly cover pages, do not sort by position."""
    assert 'position' not in _order_by_part(
      Cover.objects.filter(issue__series=any_added_issue.series))


@pytest.mark.django_db
def test_button_only_under_the_covers_after_the_first(client,
                                                      any_added_issue,
                                                      any_country):
    """No Show first button under the cover that is already first."""
    first, second = _two_covers(any_added_issue)
    client.force_login(_user('editor', any_country, editor=True))

    response = client.get(reverse('edit_covers',
                                  kwargs={'issue_id': any_added_issue.id}))

    page = response.content.decode()
    assert page.count('value="Show First"') == 1
    assert 'name="first" value="%d"' % second.id in page
    assert 'name="first" value="%d"' % first.id not in page


@pytest.mark.django_db
def test_user_who_is_not_an_editor_gets_an_error(client, any_added_issue,
                                                 any_country):
    """Only editors change the order."""
    first, second = _two_covers(any_added_issue)
    indexer = _user('indexer2', any_country, editor=False)

    response = _show_first(client, indexer, any_added_issue, second.id)

    assert 'Only editors can choose' in response.content.decode()
    assert _order(any_added_issue) == [first.id, second.id]


@pytest.mark.django_db
@pytest.mark.parametrize('editor', [True, False])
def test_post_that_is_not_show_first_gets_the_page(client, any_added_issue,
                                                   any_country, editor):
    """A POST without the Show first field gets the page and moves no
    cover, for editors and for other users."""
    first, second = _two_covers(any_added_issue)
    client.force_login(_user('poster', any_country, editor=editor))

    response = client.post(reverse('edit_covers',
                                   kwargs={'issue_id': any_added_issue.id}),
                           {'other': second.id})

    assert response.status_code == 200
    assert 'oi/edit/edit_covers.html' in [t.name for t in response.templates]
    assert _order(any_added_issue) == [first.id, second.id]


@pytest.mark.django_db
def test_cover_of_another_issue_is_not_found(client, any_added_issue,
                                             any_added_variant, any_country):
    """A cover of another issue, or a value not a number, gives 404."""
    first, second = _two_covers(any_added_issue)
    other = Cover.objects.create(issue=any_added_variant)
    editor = _user('editor', any_country, editor=True)

    response = _show_first(client, editor, any_added_issue, other.id)
    not_a_number = _show_first(client, editor, any_added_issue, 'x')

    assert response.status_code == 404
    assert not_a_number.status_code == 404
    assert _order(any_added_issue) == [first.id, second.id]


def _approved_cover(issue, indexer):
    """A cover of the issue with its approved upload, as a move needs."""
    cover = Cover.objects.create(issue=issue)
    upload = Changeset.objects.create(
      indexer=indexer, state=states.APPROVED, change_type=CTYPES['cover'])
    CoverRevision.objects.create(changeset=upload, cover=cover, issue=issue,
                                 committed=True)
    return cover


@pytest.mark.django_db
def test_cover_moved_to_another_issue_comes_as_uploaded(
      client, any_added_issue, any_added_variant, any_indexer):
    """A cover shown first and moved by an approved change of two issues
    takes its upload order among the covers of the other issue; the old
    issue keeps the order chosen for its other covers."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    others = [Cover.objects.create(issue=any_added_variant).id
              for i in range(2)]
    first, second, third = [_approved_cover(any_added_issue, any_indexer)
                            for i in range(3)]
    _show_first(client, any_indexer, any_added_issue, third.id)
    _show_first(client, any_indexer, any_added_issue, second.id)
    assert _order(any_added_issue) == [second.id, third.id, first.id]
    client.post(reverse('reserve_two_issues', kwargs={
      'issue_one_id': any_added_issue.id,
      'issue_two_id': any_added_variant.id}))
    changeset = Changeset.objects.get(change_type=CTYPES['two_issues'])
    client.post(reverse('move_cover', kwargs={'id': changeset.id,
                                              'cover_id': second.id}))

    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=any_indexer, notes='')
    Changeset.objects.get(id=changeset.id).approve(notes='')

    assert Cover.objects.get(id=second.id).issue == any_added_variant
    assert _order(any_added_variant) == others + [second.id]
    assert _order(any_added_issue) == [third.id, first.id]
