"""
An editor sets or clears the away flag on their own profile edit page;
other users neither see nor set it. The admin page of an indexer lists
the flag in its Indexing group.
"""
import re

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse

from apps.indexer.admin import IndexerAdmin
from apps.indexer.models import Indexer
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db


@pytest.fixture
def country():
    """A country for the indexers of the tests."""
    return Country.objects.get_or_create(code='XZZ',
                                         name='Test Country')[0]


def _user(country, editor):
    """
    A user with a profile, given the permission to approve changes when
    editor is True. The login name differs from the e-mail address, as
    the profile form refuses an address that is some user's login name.
    """
    user = User.objects.create_user(
      'some_user', first_name='Some', last_name='Editor',
      email='editor@example.com', password='editor')
    Indexer.objects.create(user=user, country=country,
                           seen_privacy_policy=True)
    if editor:
        user.user_permissions.add(Permission.objects.get(
          codename='can_approve', content_type__app_label='indexer'))
    return user


def _set_away(user):
    """Store the away flag of user as set, and check it reads back."""
    indexer = Indexer.objects.get(user=user)
    indexer.is_away = True
    indexer.save()
    assert Indexer.objects.get(user=user).is_away is True


def _away_boxes(client, user):
    """The away inputs on the profile edit page of user, as user sees it."""
    client.force_login(user)
    response = client.get(reverse('edit_profile',
                                  kwargs={'user_id': user.id}))
    assert response.status_code == 200
    return re.findall(r'<input[^>]*name="is_away"[^>]*>',
                      response.content.decode())


def _save_profile(client, user, country, away):
    """
    Save the profile edit form of user with the away box ticked when
    away is True, and cleared otherwise.
    """
    data = {'email': user.email, 'first_name': 'Some',
            'last_name': 'Editor', 'country': country.id,
            'seen_privacy_policy': 'on', 'issue_detail': '1',
            'cache_size': 3, 'variant_threshold': 5,
            'reprint_threshold': 6, 'items_per_page': -1}
    if away:
        data['is_away'] = 'on'
    client.force_login(user)
    response = client.post(reverse('edit_profile',
                                   kwargs={'user_id': user.id}), data)
    assert response.status_code == 302
    return Indexer.objects.get(user=user).is_away


def test_an_editor_sees_the_away_box_cleared(client, country):
    """An editor who is not away sees one away checkbox, not ticked."""
    user = _user(country, editor=True)

    boxes = _away_boxes(client, user)

    assert len(boxes) == 1
    assert 'type="checkbox"' in boxes[0]
    assert 'checked' not in boxes[0]


def test_an_editor_who_is_away_sees_the_box_ticked(client, country):
    """An editor who is away sees the away checkbox ticked."""
    user = _user(country, editor=True)
    _set_away(user)

    boxes = _away_boxes(client, user)

    assert len(boxes) == 1
    assert 'checked' in boxes[0]


def test_ticking_the_box_sets_the_editor_away(client, country):
    """An editor who saves the profile with the box ticked is away."""
    user = _user(country, editor=True)

    assert _save_profile(client, user, country, away=True) is True


def test_clearing_the_box_sets_the_editor_back(client, country):
    """
    An editor who is away and saves the profile with the box cleared is
    no longer away.
    """
    user = _user(country, editor=True)
    _set_away(user)

    assert _save_profile(client, user, country, away=False) is False


def test_a_user_who_is_not_an_editor_cannot_set_the_flag(client, country):
    """
    A user without the permission to approve changes does not see the
    away box, and a saved profile that carries it leaves the flag unset.
    """
    user = _user(country, editor=False)

    assert _away_boxes(client, user) == []
    assert _save_profile(client, user, country, away=True) is False


def test_the_admin_indexing_group_lists_the_away_flag():
    """
    The admin page of an indexer lists the away flag in its Indexing
    group, where an administrator sets it for an editor gone without
    notice.
    """
    groups = dict(IndexerAdmin.fieldsets)

    assert 'is_away' in groups['Indexing']['fields']
