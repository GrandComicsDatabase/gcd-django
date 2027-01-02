"""The mentor page tells the logged-in editor apart from the indexer it
is about."""
import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse

from apps.indexer.models import Indexer
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db


@pytest.fixture
def country():
    """A country for the indexers of the tests."""
    return Country.objects.get_or_create(code='XZZ',
                                         name='Test Country')[0]


def _editor(username, first_name, country):
    """A user who may mentor new indexers."""
    editor = User.objects.create_user(username, first_name=first_name,
                                      last_name='Editor')
    Indexer.objects.create(user=editor, country=country)
    editor.user_permissions.add(Permission.objects.get(
      codename='can_mentor', content_type__app_label='indexer'))
    return editor


def _new_indexer(country, mentor=None):
    """A new indexer, with mentor as their mentor."""
    user = User.objects.create_user('new_indexer', first_name='New',
                                    last_name='Indexer')
    Indexer.objects.create(user=user, country=country, is_new=True,
                           mentor=mentor)
    return user


def _page(client, viewer, user):
    """The mentor page of user, as viewer sees it."""
    client.force_login(viewer)
    response = client.get(reverse('mentor', kwargs={'user_id': user.id}))
    assert response.status_code == 200
    return response.content.decode()


def test_the_mentor_reads_that_they_mentor_the_indexer(client, country):
    """The mentor of the indexer reads that they mentor them; the menu
    does not link the indexer's profile as the viewer's, and the parts
    of the profile that only its owner sees are not shown."""
    mentor = _editor('mentor', 'Some', country)
    user = _new_indexer(country, mentor=mentor)

    page = _page(client, mentor, user)

    assert 'You are mentoring this Indexer' in page
    assert 'This Indexer is being mentored by' not in page
    profile = reverse('view_profile', kwargs={'user_id': user.id})
    assert 'href="%s"' % profile not in page
    assert 'Opt in for emails' not in page


def test_another_editor_reads_who_mentors_the_indexer(client, country):
    """An editor who is not the mentor reads the name of the mentor."""
    mentor = _editor('mentor', 'Some', country)
    other = _editor('other_editor', 'Other', country)
    user = _new_indexer(country, mentor=mentor)

    page = _page(client, other, user)

    assert 'This Indexer is being mentored by Some Editor' in page
    assert 'You are mentoring this Indexer' not in page


def test_the_button_takes_on_the_indexer_of_the_page(client, country):
    """The button of a new indexer without a mentor posts to the mentor
    page of that indexer."""
    editor = _editor('mentor', 'Some', country)
    user = _new_indexer(country)

    page = _page(client, editor, user)

    action = reverse('mentor', kwargs={'user_id': user.id})
    assert 'action="%s"' % action in page
    assert 'value="Mentor this Indexer"' in page
