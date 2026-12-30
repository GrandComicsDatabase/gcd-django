"""The mentoring page writes when a mentee was last logged in, and nothing
for a mentee who has not logged in yet."""
import re
from datetime import timedelta

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import timezone

from apps.indexer.models import Indexer
from apps.stddata.models import Country

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize('days, cell', [(None, ''), (3, '3 days ago')])
def test_last_login_of_a_mentee(client, days, cell):
    """The Last Login cell of a mentee is empty before the first login."""
    country = Country.objects.get_or_create(code='XZZ',
                                            name='Test Country')[0]
    mentor = User.objects.create_user('some_mentor', first_name='Some',
                                      last_name='Mentor')
    Indexer.objects.create(user=mentor, country=country)
    mentor.user_permissions.add(Permission.objects.get(
      codename='can_mentor', content_type__app_label='indexer'))
    mentee = User.objects.create_user('new_indexer', first_name='New',
                                      last_name='Indexer')
    Indexer.objects.create(user=mentee, country=country, is_new=True,
                           mentor=mentor)
    if days:
        mentee.last_login = timezone.now() - timedelta(days=days)
        mentee.save()
    client.force_login(mentor)

    response = client.get(reverse('mentoring'))

    assert response.status_code == 200
    cells = re.findall(r'<td>(.*?)</td>', response.content.decode(), re.S)
    assert 'New Indexer' in cells[0]
    assert cells[1].strip() == 'Test Country'
    assert cells[2].replace('\xa0', ' ').strip() == cell
