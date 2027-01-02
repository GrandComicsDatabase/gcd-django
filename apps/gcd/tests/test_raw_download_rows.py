# -*- coding: utf-8 -*-
"""
The download of the raw database fields of a list (`_export=db_csv` or
`_export=db_json`, in generic_sortable_list) gives one row for each
object of the list. The note under each list says that this download
"contains no many-to-many relationships": a series with two external
links, an issue with two brand emblems, or an issue with two images, is
still one row, and the download has no column for these relations. The
scalar fields and the ids of the foreign keys stay in it.
"""
import csv
import io
import json

import pytest
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse

from apps.gcd.models import Brand, Issue, Publisher, Series
from apps.gcd.models.datasource import ExternalLink, ExternalSite
from apps.gcd.models.image import Image, ImageType
from apps.gcd.models.series import SeriesPublicationType
from apps.stddata.models import Country, Language

EXPORTS = ['db_csv', 'db_json']


@pytest.fixture
def publisher_with_links(db):
    """
    A publisher with one series that has two external links, and one
    issue of that series with two brand emblems.
    """
    country = Country.objects.create(code='rx', name='Raw Export Country')
    language = Language.objects.create(code='rx', name='Raw Export Language')
    publisher = Publisher.objects.create(
        name='Raw Export Publisher', country=country, year_began=1950)
    series = Series.objects.create(
        name='Raw Export Series', sort_name='Raw Export Series',
        year_began=1950, country=country, language=language,
        publisher=publisher, is_comics_publication=True,
        has_gallery=False, publication_dates='1950', issue_count=1,
        publication_type=SeriesPublicationType.objects.create(
            name='Raw Export Type'))
    site = ExternalSite.objects.create(site='Raw Export Site',
                                       matching='example.org')
    series.external_link.add(
        ExternalLink.objects.create(site=site,
                                    link='https://example.org/1'),
        ExternalLink.objects.create(site=site,
                                    link='https://example.org/2'))
    issue = Issue.objects.create(
        number='1', series=series, sort_code=0,
        publication_date='1950', key_date='1950-01-00')
    issue.brand_emblem.add(
        Brand.objects.create(name='Raw Export Emblem 1', year_began=1950),
        Brand.objects.create(name='Raw Export Emblem 2', year_began=1950))
    return publisher, series, issue


def _rows(client, django_user_model, url, export, model):
    """
    Return the rows of the raw download of the list at url, read as a
    logged-in user, each as a dict of field name to value. The .csv file
    heads its columns with the verbose names of the fields of model.
    """
    client.force_login(django_user_model.objects.create_user(
        'raw_export_user'))
    response = client.get(url, {'_export': export})
    assert response.status_code == 200
    if response.streaming:
        content = b''.join(response.streaming_content)
    else:
        content = response.content
    # the .csv file starts with a byte order mark
    content = content.decode('utf-8-sig')
    if export == 'db_json':
        return json.loads(content)
    names = {str(field.verbose_name): field.name
             for field in model._meta.get_fields()
             if hasattr(field, 'verbose_name')}
    return [{names.get(column, column): value
             for column, value in row.items()}
            for row in csv.DictReader(io.StringIO(content))]


@pytest.mark.parametrize('export', EXPORTS)
def test_series_with_two_external_links_is_one_row(
        client, django_user_model, publisher_with_links, export):
    """
    The series list of a publisher downloads its series with two
    external links as one row, without the external_link column, and
    with its name and the id of its publisher.
    """
    publisher, series, _ = publisher_with_links
    url = reverse('show_publisher', kwargs={'publisher_id': publisher.id})

    rows = _rows(client, django_user_model, url, export, Series)

    assert len(rows) == 1
    assert 'external_link' not in rows[0]
    assert str(rows[0]['id']) == str(series.id)
    assert rows[0]['name'] == series.name
    assert str(rows[0]['publisher']) == str(publisher.id)


@pytest.mark.parametrize('export', EXPORTS)
def test_issue_with_two_brand_emblems_is_one_row(
        client, django_user_model, publisher_with_links, export):
    """
    The issue list of a publisher downloads its issue with two brand
    emblems as one row, without the brand_emblem column, and with its
    number and the id of its series.
    """
    publisher, series, issue = publisher_with_links
    # this route has no name
    url = '/publisher/%d/issues/' % publisher.id

    rows = _rows(client, django_user_model, url, export, Issue)

    assert len(rows) == 1
    assert 'brand_emblem' not in rows[0]
    assert str(rows[0]['id']) == str(issue.id)
    assert rows[0]['number'] == issue.number
    assert str(rows[0]['series']) == str(series.id)


@pytest.mark.parametrize('export', EXPORTS)
def test_issue_with_two_images_is_one_row(
        client, django_user_model, publisher_with_links, export):
    """
    The issue list of a publisher downloads its issue with two images
    (the generic relation image_resources of Issue) as one row, without
    the image_resources column, and with its number.
    """
    publisher, _, issue = publisher_with_links
    image_type = ImageType.objects.create(
        name='Raw Export Image Type', unique=False,
        description='Raw Export Image Type')
    content_type = ContentType.objects.get_for_model(Issue)
    # bulk_create skips Image.save, which reads the image file
    Image.objects.bulk_create([
        Image(content_type=content_type, object_id=issue.id,
              type=image_type, image_file=name)
        for name in ('raw_export_1.jpg', 'raw_export_2.jpg')])
    # this route has no name
    url = '/publisher/%d/issues/' % publisher.id

    rows = _rows(client, django_user_model, url, export, Issue)

    assert len(rows) == 1
    assert 'image_resources' not in rows[0]
    assert str(rows[0]['id']) == str(issue.id)
    assert rows[0]['number'] == issue.number
