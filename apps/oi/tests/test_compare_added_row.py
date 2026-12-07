"""
On the compare page of an edit, the table has the columns Field, Previous
and Change. A name or a data source that the edit adds has no previous
version: its row has an empty Previous cell and its value under Change.
On the compare page of an add, with the columns Field and Added, the row
of an added name has one value cell.
"""
import re

import pytest

from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import (
    Character, Creator, CreatorDegree, Degree, NameType, School, SourceType)
from apps.oi import states
from apps.oi.models import (
    Changeset, CharacterNameDetailRevision, CharacterRevision, CTYPES,
    CreatorDegreeRevision, CreatorNameDetailRevision, CreatorRevision,
    DataSourceRevision)
from apps.stddata.models import Date, Script


@pytest.fixture
def logged_in_indexer(client, any_indexer):
    """
    The indexer, logged in, who reserves the records for the edits; as
    superuser it passes the permission checks of the OI views.
    """
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


def _approve(changeset):
    """Submit, assign and approve the changeset, as an editor does."""
    changeset.submit(notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.assign(approver=User.objects.get(id=changeset.indexer.id),
                     notes='')
    changeset = Changeset.objects.get(id=changeset.id)
    changeset.approve(notes='')


def _reserve(client, model_name, record):
    """The open changeset of an edit of the record, made via the OI."""
    response = client.post(reverse('reserve_revision',
                                   kwargs={'model_name': model_name,
                                           'id': record.id}))
    assert response.status_code == 302
    return Changeset.objects.get(state=states.OPEN,
                                 change_type=CTYPES[model_name])


def _compare(client, changeset):
    """The compare page of the changeset."""
    response = client.get(reverse('compare', kwargs={'id': changeset.id}))
    assert response.status_code == 200
    return response.content.decode()


def _header(content):
    """The texts of the header cells of the comparison table."""
    table = content.split('<table class="comparison', 1)[1]
    row = table.split('</tr>', 1)[0]
    return [re.sub(r'<[^>]+>', '', cell).split('/')[0].strip()
            for cell in re.findall(r'<th[^>]*>(.*?)</th>', row, re.S)]


def _row(content, value):
    """
    The class of the table row that shows the value, and the texts of its
    cells.
    """
    for row in content.split('<tr')[1:]:
        row = row.split('</tr>', 1)[0]
        cells = [re.sub(r'<[^>]+>', '', cell).strip()
                 for cell in re.findall(r'<td[^>]*>(.*?)</td>', row, re.S)]
        if value in cells:
            return re.search(r'class="([^"]*)"', row).group(1), cells
    raise AssertionError('no row shows %r' % value)


def _add_character(indexer, language):
    """A character with one name, added via the OI and approved."""
    changeset = Changeset.objects.create(indexer=indexer,
                                         state=states.OPEN,
                                         change_type=CTYPES['character'])
    revision = CharacterRevision.objects.create(
      changeset=changeset, name='Test Hero', sort_name='Test Hero',
      language=language)
    CharacterNameDetailRevision.objects.create(
      changeset=changeset, character_revision=revision, name='Test Hero',
      sort_name='Test Hero', is_official_name=True)
    _approve(changeset)
    return Character.objects.get(name='Test Hero')


def _latin():
    """The script of the creator names."""
    return Script.objects.get_or_create(
      code='Latn', defaults={'number': 215, 'name': 'Latin'})[0]


def _add_creator(indexer):
    """A creator with one name, added via the OI and approved."""
    changeset = Changeset.objects.create(indexer=indexer,
                                         state=states.OPEN,
                                         change_type=CTYPES['creator'])
    revision = CreatorRevision.objects.create(
      changeset=changeset, gcd_official_name='Alex Example',
      birth_date=Date.objects.create(year='1940'),
      death_date=Date.objects.create())
    CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=revision, name='Alex Example',
      sort_name='Example, Alex', is_official_name=True,
      type=NameType.objects.get_or_create(type='Studio')[0],
      in_script=_latin())
    _approve(changeset)
    return Creator.objects.get(gcd_official_name='Alex Example')


@pytest.mark.django_db
def test_name_added_in_a_character_edit_is_under_change(
        client, logged_in_indexer, any_language):
    """
    The row of a name that a character edit adds: Previous empty, the
    name under Change, highlighted as added.
    """
    character = _add_character(logged_in_indexer, any_language)
    changeset = _reserve(client, 'character', character)
    CharacterNameDetailRevision.objects.create(
      changeset=changeset,
      character_revision=changeset.characterrevisions.get(),
      character=character, name='Added Name', sort_name='Added Name')

    content = _compare(client, changeset)

    assert _header(content) == ['Field', 'Previous', 'Change']
    row_class, cells = _row(content, 'Added Name')
    assert cells == ['Name', '', 'Added Name']
    assert 'added' in row_class.split()


@pytest.mark.django_db
def test_name_and_sources_added_in_a_creator_edit_are_under_change(
        client, logged_in_indexer):
    """
    A creator edit that adds a name, a source for the bio and a source
    for the birth place: each added value has an empty Previous cell.
    """
    creator = _add_creator(logged_in_indexer)
    changeset = _reserve(client, 'creator', creator)
    revision = changeset.creatorrevisions.get()
    CreatorNameDetailRevision.objects.create(
      changeset=changeset, creator_revision=revision, creator=creator,
      name='Added Name', sort_name='Added Name',
      type=NameType.objects.get(type='Studio'), in_script=_latin())
    source_type = SourceType.objects.create(type='Test Source Type')
    for field in ['bio', 'birth_place']:
        DataSourceRevision.objects.create(
          changeset=changeset, sourced_revision=revision,
          source_type=source_type, field=field,
          source_description='Added source for %s' % field)

    content = _compare(client, changeset)

    assert _header(content) == ['Field', 'Previous', 'Change']
    assert _row(content, 'Added Name')[1] == ['Name', '', 'Added Name']
    for field in ['bio', 'birth_place']:
        description = 'Added source for %s' % field
        assert _row(content, description)[1] == [
          'Source Description', '', description]


@pytest.mark.django_db
def test_source_added_in_a_creator_degree_edit_is_under_change(
        client, logged_in_indexer):
    """
    The source that an edit adds to a record with one source for the
    whole record: Previous empty, the source under Change.
    """
    creator = _add_creator(logged_in_indexer)
    changeset = Changeset.objects.create(
      indexer=logged_in_indexer, state=states.OPEN,
      change_type=CTYPES['creator_degree'])
    revision = CreatorDegreeRevision.objects.create(
      changeset=changeset, creator=creator,
      school=School.objects.create(school_name='Test School'),
      degree=Degree.objects.create(degree_name='Test Degree'),
      degree_year=1970, notes='')
    _approve(changeset)
    degree = CreatorDegree.objects.get(
      id=CreatorDegreeRevision.objects.get(id=revision.id).creator_degree_id)
    changeset = _reserve(client, 'creator_degree', degree)
    DataSourceRevision.objects.create(
      changeset=changeset,
      sourced_revision=changeset.creatordegreerevisions.get(),
      source_type=SourceType.objects.create(type='Test Source Type'),
      source_description='Added source', field='')

    content = _compare(client, changeset)

    assert _header(content) == ['Field', 'Previous', 'Change']
    assert _row(content, 'Added source')[1] == [
      'Source Description', '', 'Added source']


@pytest.mark.django_db
def test_name_of_an_added_character_has_one_value_cell(
        client, logged_in_indexer, any_language):
    """
    On the compare page of a new character, Field and Added: the row of
    its name has the name in the one value cell.
    """
    changeset = Changeset.objects.create(indexer=logged_in_indexer,
                                         state=states.OPEN,
                                         change_type=CTYPES['character'])
    revision = CharacterRevision.objects.create(
      changeset=changeset, name='Test Hero', sort_name='Test Hero',
      language=any_language)
    CharacterNameDetailRevision.objects.create(
      changeset=changeset, character_revision=revision, name='New Name',
      sort_name='New Name', is_official_name=True)

    content = _compare(client, changeset)

    assert _header(content) == ['Field', 'Added']
    row_class, cells = _row(content, 'New Name')
    assert cells == ['Name', 'New Name']
    assert 'added' in row_class.split()


@pytest.mark.django_db
def test_name_kept_in_a_creator_edit_has_both_value_cells(
        client, logged_in_indexer):
    """
    The row of a name that a creator edit keeps has its previous version:
    the name under Previous and under Change, with no empty cell.
    """
    creator = _add_creator(logged_in_indexer)
    changeset = _reserve(client, 'creator', creator)

    content = _compare(client, changeset)

    assert _header(content) == ['Field', 'Previous', 'Change']
    assert _row(content, 'Alex Example')[1] == [
      'Name', 'Alex Example', 'Alex Example']
