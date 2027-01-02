"""The dates of a creator that is deleted, in the history of the site."""
import pytest

from apps.gcd.models import Creator, CreatorNameDetail
from apps.oi import states
from apps.oi.models import (
    Changeset, CreatorNameDetailRevision, CreatorRevision, CTYPES)
from apps.oi.views import _do_reserve
from apps.stddata.models import Date, Script

pytestmark = pytest.mark.django_db


@pytest.fixture
def creator(any_indexer):
    """Return a published creator with a birth and a death date."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    names = {'name': 'Test Creator', 'sort_name': 'Creator, Test',
             'is_official_name': True, 'in_script': script}
    creator = Creator.objects.create(
      gcd_official_name='Test Creator', sort_name='Creator, Test',
      whos_who='', birth_date=Date.objects.create(year='1901'),
      death_date=Date.objects.create(year='1977'))
    detail = CreatorNameDetail.objects.create(creator=creator, **names)
    published = Changeset.objects.create(
      state=states.APPROVED, indexer=any_indexer,
      change_type=CTYPES['creator'])
    CreatorRevision.objects.create(
      changeset=published, creator=creator, gcd_official_name='Test Creator',
      birth_date=Date.objects.create(year='1901'),
      death_date=Date.objects.create(year='1977'))
    CreatorNameDetailRevision.objects.create(
      changeset=published, creator=creator, creator_name_detail=detail,
      **names)
    return creator


def test_deleted_creator_keeps_the_dates_of_its_change(creator, any_indexer):
    """The change has date records of its own, before and after approval."""
    changeset = _do_reserve(any_indexer, creator, 'creator', delete=True)
    revision = changeset.creatorrevisions.get()
    own_dates = revision.birth_date_id, revision.death_date_id
    assert not {creator.birth_date_id, creator.death_date_id} & set(own_dates)
    changeset.state = states.REVIEWING
    changeset.approver = any_indexer
    changeset.save()
    changeset.approve()

    revision = CreatorRevision.objects.get(id=revision.id)
    assert revision.deleted and revision.creator.deleted
    assert (revision.birth_date_id, revision.death_date_id) == own_dates
    assert revision.birth_date.year == '1901'
    assert revision.death_date.year == '1977'
