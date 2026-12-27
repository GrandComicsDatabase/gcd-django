"""Each entry of a picker is on one of its pages, and on one only.

A picker lists ten entries and reads the next ten when its list is
scrolled to the end.  Each ten are a query of their own, with LIMIT and
OFFSET, so the order of the list must leave no two entries tied: the
database may return tied entries in another order on each query, and
then one of them is listed twice and another never.
"""
import io
import json

import pytest
from PIL import Image as PILImage
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Character, Feature, FeatureLogo, FeatureType,
                             Image, ImageType, Publisher)
from apps.stddata.models import Country, Language

NAME = 'Test Hero'
LONGER_NAME = 'Test Hero Squad'
COUNT = 45  # entries of one year, five pages of the list

pytestmark = pytest.mark.django_db


@pytest.fixture
def picker_client(client):
    """Return a client signed in as a user: the pickers ask for a login."""
    client.force_login(User.objects.create_user('picker_user'))
    return client


@pytest.fixture
def language():
    """Return the language of the test entries."""
    return Language.objects.get_or_create(
      code='zz', defaults={'name': 'Test language'})[0]


def _names():
    """Return the names of the entries: most are NAME, some hold it."""
    return [LONGER_NAME if number % 9 == 0 else NAME
            for number in range(COUNT)]


def _character(language, name=NAME, disambiguation=''):
    """Create a character with the fields that order the picker's list."""
    return Character.objects.create(
      name=name, sort_name=name, disambiguation=disambiguation,
      description='', notes='', year_first_published=2000,
      language=language)


def _characters(language):
    """Create the characters of the names and return their ids."""
    return [_character(language, name).id for name in _names()]


def _features(language):
    """Create the features of the names and return their ids."""
    feature_type = FeatureType.objects.get_or_create(
      id=1, defaults={'name': 'feature'})[0]
    return [Feature.objects.create(
              name=name, sort_name=name, genre='', description='', notes='',
              year_first_published=2000, language=language,
              feature_type=feature_type).id
            for name in _names()]


def _publishers(language):
    """Create the publishers of the names and return their ids."""
    country = Country.objects.get_or_create(
      code='zz', defaults={'name': 'Test country'})[0]
    return [Publisher.objects.create(name=name, year_began=2000,
                                     country=country).id
            for name in _names()]


def _listed(client, picker, text):
    """Return the ids that a picker lists for a text, over all its pages."""
    listed, page, more = [], 1, True
    while more:
        data = client.get(reverse(picker), {'q': text, 'page': page}).json()
        listed += [int(result['id']) for result in data['results']]
        more = data['pagination']['more']
        page += 1
    return listed


@pytest.mark.parametrize('picker, text, make', [
  ('character_autocomplete', NAME, _characters),
  ('feature_autocomplete', 'Test Her', _features),
  ('publisher_autocomplete', '', _publishers),
], ids=['whole name', 'part of a name', 'no text'])
def test_picker_lists_each_entry_once(picker_client, language, picker,
                                      text, make):
    """Five pages of entries that tie in the order lose none of them."""
    made = make(language)

    listed = [pk for pk in _listed(picker_client, picker, text)
              if pk in made]

    assert sorted(listed) == sorted(made)


def test_characters_of_a_name_and_year_follow_their_disambiguation(
        picker_client, language):
    """Characters that tie in name and year come by disambiguation, then id.

    Two of them tie in the disambiguation too, as the same character in
    two languages does: the older record comes first.
    """
    last = _character(language, disambiguation='Version C')
    first = _character(language, disambiguation='Version A')
    second = _character(language, disambiguation='Version A')
    middle = _character(language, disambiguation='Version B')

    listed = _listed(picker_client, 'character_autocomplete', NAME)

    assert listed == [first.id, second.id, middle.id, last.id]


def _name_page(client, **params):
    """Fetch the Story picker's results without counting all matches."""
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('character_name_autocomplete'), params)
    assert response.status_code == 200
    assert not [q['sql'] for q in queries
                if 'gcd_character_name_detail' in q['sql']
                and 'COUNT(' in q['sql'].upper()]
    return response.json()


@pytest.mark.parametrize('text', [NAME, 'Test Her'])
@pytest.mark.parametrize('size', [0, 10, 11, 20, 21])
def test_character_name_pages(picker_client, language, size, text):
    """Keep the extra match for the next page, including tied names."""
    names = []
    for i in range(size):
        name = NAME if i < 10 else LONGER_NAME
        names.append(_character(language).character_names.create(
          name=name, sort_name=name))

    for start in range(0, max(1, size), 10):
        data = _name_page(picker_client, q=text, page=start // 10 + 1)
        assert data['pagination']['more'] == (size > start + 10)
        assert data['results'] == [
          {'id': str(n.pk), 'text': str(n), 'selected_text': str(n)}
          for n in names[start:start + 10]]


def test_character_name_open_and_last_page(picker_client, language):
    """Opening the picker respects the current character and its aliases."""
    hero = _character(language)
    names = [hero.character_names.create(name=f'Alias {i:02}',
                                         sort_name=f'Alias {i:02}')
             for i in range(11)]
    _character(language).character_names.create(name=NAME, sort_name=NAME)
    params = {'forward': json.dumps({'current_character_id': names[0].pk})}

    first = _name_page(picker_client, **params)
    assert first['pagination']['more']
    assert [r['id'] for r in first['results']] == [
      str(n.pk) for n in names[:10]]
    last = _name_page(picker_client, page=2, **params)
    assert not last['pagination']['more']
    assert [r['id'] for r in last['results']] == [str(names[-1].pk)]
    assert picker_client.get(reverse('character_name_autocomplete'),
                             dict(params, page='last')).json() == last


@pytest.mark.parametrize('picker', ['character_name_autocomplete',
                                    'feature_logo_autocomplete'])
@pytest.mark.parametrize('page', [0, -1, 2, 'invalid', 10**30])
def test_invalid_name_page(picker_client, picker, page):
    """An invalid page or a page beyond the results is still a 404."""
    response = picker_client.get(reverse(picker), {'q': NAME, 'page': page})
    assert response.status_code == 404


def _assert_logo_lookahead(queries, text, page):
    """Read one extra logo to check for another page, not a total."""
    table = connection.ops.quote_name(FeatureLogo._meta.db_table)
    statements = [q['sql'] for q in queries if table in q['sql']]
    assert not any('COUNT(' in sql.upper() for sql in statements)

    # Only the page query includes the substring match, even when it
    # unions those rows with the results of an exact-name lookup.
    page_queries = [sql for sql in statements if f'FROM {table}' in sql
                    and (not text or ' LIKE ' in sql)]
    assert len(page_queries) == 1
    offset = (page - 1) * 10
    limit = connection.ops.limit_offset_sql(offset, offset + 11)
    assert page_queries[0].endswith(limit)


@pytest.mark.parametrize('size', [0, 10, 11, 20, 21])
def test_feature_logo_exact_pages(picker_client, size):
    """Tied exact matches appear once each, even at page boundaries."""
    logos = [FeatureLogo.objects.create(name=NAME, sort_name=NAME)
             for _ in range(size)]
    url = reverse('feature_logo_autocomplete')
    listed = []
    for start in range(0, max(1, size), 10):
        page = start // 10 + 1
        with CaptureQueriesContext(connection) as queries:
            data = picker_client.get(url, {'q': NAME, 'page': page}).json()
        _assert_logo_lookahead(queries, NAME, page)
        assert len(data['results']) == min(10, size - start)
        assert data['pagination']['more'] == (size > start + 10)
        listed.extend(row['id'] for row in data['results'])

    assert sorted(listed) == sorted(str(logo.pk) for logo in logos)
    assert picker_client.get(url, {'q': NAME, 'page': 'last'}).json() == data


def _image_reads(queries):
    table = connection.ops.quote_name(Image._meta.db_table)
    return [q for q in queries if f'FROM {table}' in q['sql']]


@pytest.mark.parametrize('text, page, start, end, more', [
  ('', 1, 0, 10, True),
  ('Strip', 2, 10, 12, False),
  ('Strip 05', 1, 5, 6, False),
  ('Unknown strip', 1, 0, 0, False),
])
def test_feature_logo_page_images(picker_client, text, page, start, end, more):
    """Look up images once per page, even when none of the logos has one."""
    logos = [FeatureLogo.objects.create(name=f'Strip {i:02}',
                                        sort_name=f'Strip {i:02}')
             for i in range(12)]
    with CaptureQueriesContext(connection) as queries:
        response = picker_client.get(reverse('feature_logo_autocomplete'),
                                     {'q': text, 'page': page})

    _assert_logo_lookahead(queries, text, page)
    data = response.json()
    assert data['results'] == [
      {'id': str(logo.pk), 'text': logo.name, 'selected_text': logo.name}
      for logo in logos[start:end]]
    assert data['pagination']['more'] == more
    assert len(_image_reads(queries)) == (1 if data['results'] else 0)


def test_feature_logo_labels(picker_client, settings, tmp_path):
    """Use the current icon for both labels, or the original text fallback."""
    settings.MEDIA_ROOT = f'{tmp_path}/'
    scan_type, _ = ImageType.objects.get_or_create(
      id=6, defaults={'name': 'FeatureLogo', 'description': 'Feature Logo'})
    other_type = ImageType.objects.create(name='Other scan')
    scanned = FeatureLogo.objects.create(name='A', sort_name='A', generic=True)
    generic = FeatureLogo.objects.create(name='B', sort_name='B', generic=True)
    plain = FeatureLogo.objects.create(name='C', sort_name='C')
    scan = Image.objects.create(object=scanned, type=scan_type)
    content = io.BytesIO()
    PILImage.new('RGB', (120, 60), 'blue').save(content, 'JPEG')
    scan.image_file.save('logo.jpg', ContentFile(content.getvalue()))
    Image.objects.create(object=generic, type=scan_type, deleted=True)
    Image.objects.create(object=plain, type=other_type)
    Image.objects.create(
      content_type=ContentType.objects.get_for_model(Feature),
      object_id=plain.pk, type=scan_type)

    with CaptureQueriesContext(connection) as queries:
        data = picker_client.get(reverse('feature_logo_autocomplete')).json()

    icon = f'A <img src="{scan.icon_url}">'
    assert data['results'] == [
      {'id': str(logo.pk), 'text': label, 'selected_text': label}
      for logo, label in [(scanned, icon), (generic, 'B [generic]'),
                          (plain, 'C')]]
    assert len(_image_reads(queries)) == 1


def test_feature_logo_duplicate_images(picker_client):
    """Do not silently pick a scan when a logo has two current images."""
    scan_type, _ = ImageType.objects.get_or_create(
      id=6, defaults={'name': 'FeatureLogo', 'description': 'Feature Logo'})
    logo = FeatureLogo.objects.create(name='Strip', sort_name='Strip')
    for _ in range(2):
        Image.objects.create(object=logo, type=scan_type)
    with pytest.raises(Image.MultipleObjectsReturned):
        picker_client.get(reverse('feature_logo_autocomplete'))
