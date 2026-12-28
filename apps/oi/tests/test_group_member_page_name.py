"""The page that adds a member to a group names a group member.

Its heading and its submit button read "Group Member", as the link on
the group page that opens it reads "Add Group Member".
"""
import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import Group
from apps.stddata.models import Language

pytestmark = pytest.mark.django_db


@pytest.fixture
def editor(any_indexer):
    """A user with the permission to reserve, which the add page needs."""
    any_indexer.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    return any_indexer


def test_group_member_page_names_a_group_member(client, editor):
    """Heading and button of the add page name a group member."""
    language = Language.objects.get_or_create(
      code='en', defaults={'name': 'English'})[0]
    group = Group.objects.create(
      name='Test Team', sort_name='Test Team', description='', notes='',
      year_first_published=1960, language=language)
    client.force_login(editor)

    response = client.get(reverse('add_group_member',
                                  kwargs={'group_id': group.id}))

    assert response.status_code == 200
    page = response.content.decode()
    assert 'Adding Group Member' in page
    assert 'Submit New Group Member' in page
    assert 'Submit New a ' not in page
