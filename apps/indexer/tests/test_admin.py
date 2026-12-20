import re

import pytest
from django.contrib.auth.models import Group, Permission, User

from apps.indexer.models import Indexer
from apps.stddata.models import Country, Language

pytestmark = pytest.mark.django_db

ADD_URL = '/admin/indexer/indexer/add/'
CHANGE_URL = '/admin/indexer/indexer/%d/change/'
DELETE_URL = '/admin/indexer/indexer/%d/delete/'
LIST_URL = '/admin/indexer/indexer/'
USER_CHANGE_URL = '/admin/auth/user/%d/change/'
USER_DELETE_URL = '/admin/auth/user/%d/delete/'
USER_LIST_URL = '/admin/auth/user/'
COUNTRY_DELETE_URL = '/admin/stddata/country/%d/delete/'


@pytest.fixture
def editor():
    group = Group.objects.create(name='editor')
    group.permissions.add(Permission.objects.get(codename='can_mentor'))
    user = User.objects.create_user('an_editor')
    user.groups.add(group)
    return user


@pytest.fixture
def former_editor():
    return User.objects.create_user('former_editor')


@pytest.fixture
def indexer():
    """
    An indexer whose own user, like the admin user, is not an editor.
    """
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    return Indexer.objects.create(user=User.objects.create_user('an_indexer'),
                                  country=country)


def _mentor_options(response):
    """
    The ids of the users offered in the Mentor list of the rendered page.
    """
    select = re.search(r'<select name="mentor".*?</select>',
                       response.content.decode(), re.DOTALL).group()
    return {int(pk) for pk in re.findall(r'<option value="(\d+)"', select)}


def _save(admin_client, indexer, mentor):
    language = Language.objects.get_or_create(code='xzz',
                                              name='Test Language')[0]
    return admin_client.post(
      CHANGE_URL % indexer.id,
      {'user': indexer.user_id, 'country': indexer.country_id,
       'languages': [language.id], 'max_reservations': 1, 'max_ongoing': 0,
       'mentor': mentor.id, '_save': 'Save'})


def test_change_page_offers_only_editors_as_mentor(admin_client, editor,
                                                   indexer):
    response = admin_client.get(CHANGE_URL % indexer.id)

    assert response.status_code == 200
    assert _mentor_options(response) == {editor.id}


def test_add_page_offers_only_editors_as_mentor(admin_client, editor, indexer):
    response = admin_client.get(ADD_URL)

    assert response.status_code == 200
    assert _mentor_options(response) == {editor.id}


def test_current_mentor_is_kept_if_no_longer_an_editor(admin_client, editor,
                                                       former_editor, indexer):
    indexer.mentor = former_editor
    indexer.save()

    response = admin_client.get(CHANGE_URL % indexer.id)

    assert _mentor_options(response) == {editor.id, former_editor.id}


def test_indexer_keeping_a_former_editor_as_mentor_can_be_saved(
      admin_client, former_editor, indexer):
    indexer.mentor = former_editor
    indexer.save()

    response = _save(admin_client, indexer, former_editor)

    assert response.status_code == 302
    indexer.refresh_from_db()
    assert indexer.mentor == former_editor


def test_user_who_is_not_an_editor_cannot_be_set_as_mentor(
      admin_client, editor, former_editor, indexer):
    response = _save(admin_client, indexer, former_editor)

    assert response.status_code == 200
    assert 'mentor' in response.context['adminform'].form.errors
    indexer.refresh_from_db()
    assert indexer.mentor is None


def test_editor_can_be_set_as_mentor(admin_client, editor, indexer):
    response = _save(admin_client, indexer, editor)

    assert response.status_code == 302
    indexer.refresh_from_db()
    assert indexer.mentor == editor


def test_page_opens_for_staff_who_can_only_view_it(client, indexer):
    staff = User.objects.create_user('view_only', is_staff=True)
    staff.user_permissions.add(Permission.objects.get(codename='view_indexer'))
    client.force_login(staff)

    response = client.get(CHANGE_URL % indexer.id)

    assert response.status_code == 200
    assert b'<select name="mentor"' not in response.content


def test_user_change_page_has_no_delete_link(admin_client, indexer):
    """
    #991: an account is never deleted, so the change page of a user in
    the admin offers no Delete link, not even to a superuser.
    """
    response = admin_client.get(USER_CHANGE_URL % indexer.user_id)

    assert response.status_code == 200
    assert (USER_DELETE_URL % indexer.user_id).encode() \
        not in response.content


def test_user_delete_is_refused(admin_client, indexer):
    """
    #991: a confirmed delete of a user in the admin is refused, and the
    user keeps its account and its indexer profile.
    """
    response = admin_client.post(USER_DELETE_URL % indexer.user_id,
                                 {'post': 'yes'})

    assert response.status_code == 403
    assert User.objects.filter(pk=indexer.user_id).exists()
    assert Indexer.objects.filter(pk=indexer.id).exists()


def test_user_list_action_does_not_delete(admin_client, indexer):
    """
    #991: the user list in the admin offers no "Delete selected users"
    action, and a request for it deletes nothing.
    """
    response = admin_client.get(USER_LIST_URL)

    assert response.status_code == 200
    assert b'value="delete_selected"' not in response.content

    admin_client.post(USER_LIST_URL,
                      {'action': 'delete_selected',
                       '_selected_action': [indexer.user_id],
                       'post': 'yes'})

    assert User.objects.filter(pk=indexer.user_id).exists()
    assert Indexer.objects.filter(pk=indexer.id).exists()


def test_indexer_delete_is_refused(admin_client, indexer):
    """
    #991: the indexer profile is part of the account, so the admin offers
    no Delete link and no delete action for it, and refuses a delete.
    """
    response = admin_client.get(CHANGE_URL % indexer.id)
    assert response.status_code == 200
    assert (DELETE_URL % indexer.id).encode() not in response.content

    response = admin_client.get(LIST_URL)
    assert response.status_code == 200
    assert b'value="delete_selected"' not in response.content

    response = admin_client.post(DELETE_URL % indexer.id, {'post': 'yes'})
    assert response.status_code == 403

    admin_client.post(LIST_URL,
                      {'action': 'delete_selected',
                       '_selected_action': [indexer.id],
                       'post': 'yes'})
    assert Indexer.objects.filter(pk=indexer.id).exists()


def test_country_delete_keeps_its_indexers(admin_client, indexer):
    """
    #991: deleting a country in the admin would delete the profiles of its
    indexers with it, so it is refused while an indexer has the country.
    """
    response = admin_client.post(COUNTRY_DELETE_URL % indexer.country_id,
                                 {'post': 'yes'})

    assert response.status_code == 403
    assert Country.objects.filter(pk=indexer.country_id).exists()
    assert Indexer.objects.filter(pk=indexer.id).exists()


def test_user_change_page_keeps_active_box(admin_client, indexer):
    """
    The user admin stays Django's own: the change page keeps the Active
    box, the way an account is closed, and the password change link.
    """
    response = admin_client.get(USER_CHANGE_URL % indexer.user_id)

    assert response.status_code == 200
    assert b'name="is_active"' in response.content
    assert b'../password/' in response.content


def test_staff_with_delete_permission_cannot_delete(client, indexer):
    """
    #991: the refusal holds for every admin user, not only superusers: a
    staff member who holds the delete permissions for users and indexers
    gets no Delete link, no delete action and a 403 on the delete URL.
    """
    staff = User.objects.create_user('staff_with_delete', is_staff=True)
    for codename in ('view_user', 'change_user', 'delete_user',
                     'view_indexer', 'change_indexer', 'delete_indexer'):
        staff.user_permissions.add(Permission.objects.get(codename=codename))
    client.force_login(staff)

    for change_url, delete_url, list_url, pk in (
          (USER_CHANGE_URL, USER_DELETE_URL, USER_LIST_URL, indexer.user_id),
          (CHANGE_URL, DELETE_URL, LIST_URL, indexer.id)):
        response = client.get(change_url % pk)
        assert response.status_code == 200
        assert (delete_url % pk).encode() not in response.content

        response = client.get(list_url)
        assert response.status_code == 200
        assert b'value="delete_selected"' not in response.content

        response = client.post(delete_url % pk, {'post': 'yes'})
        assert response.status_code == 403

    assert User.objects.filter(pk=indexer.user_id).exists()
    assert Indexer.objects.filter(pk=indexer.id).exists()
