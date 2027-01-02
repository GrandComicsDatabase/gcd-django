"""
The CSV and JSON downloads of the lists hold the names and numbers that
the page shows, without its HTML and without the word None.
"""
import csv
import io
import json
from urllib.parse import quote

import pytest
from django.contrib.contenttypes.models import ContentType
from django.core.files.base import ContentFile
from PIL import Image as PillowImage

from apps.gcd.models import (
    Brand, BrandGroup, BrandUse, Character, CharacterNameDetail, Creator,
    CreatorNameDetail, CreditType, Group, GroupNameDetail, Image, ImageType,
    IndiciaPublisher, Issue, Printer, Publisher, Series, Story,
    StoryCharacter, StoryCredit, StoryGroup, StoryType)
from apps.stddata.models import Country, Date, Language, Script

# names with each character that HTML or CSV writes in its own way
PUBLISHER = 'Zorn & Sons, "Best" <1950>'
CREATOR = 'Zorn, "Z" & Daughter <pen name>'
KEYWORD = 'zorn & "key"'
TITLE = 'First, "Zorn" & Co <part 1>'

GROUPS = "Publisher's Brand Group(s)"
EMBLEM = "Publisher's Brand Emblem"
INDICIA = 'Indicia / Colophon Publisher'


def _emblem_picture(emblem):
    """Upload a picture of the brand emblem."""
    data = io.BytesIO()
    PillowImage.new('RGB', (60, 20), 'white').save(data, 'JPEG')
    image = Image.objects.create(
        type=ImageType.objects.get(id=3), object_id=emblem.id,
        content_type=ContentType.objects.get_for_model(emblem))
    image.image_file.save('emblem.jpg', ContentFile(data.getvalue()))


def _creator_name(text):
    """Create a creator with one name and return the name."""
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name=text, sort_name=text,
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    return CreatorNameDetail.objects.create(name=text, creator=creator,
                                            in_script=script)


@pytest.fixture
def catalog(db, settings, tmp_path):
    """
    Create a publisher with records in each list, and return the ids
    that the addresses of the lists need.

    Its series has one issue without an indicia publisher, one with none
    printed and one with a named one.
    """
    settings.MEDIA_ROOT = str(tmp_path)
    settings.FAKE_IMAGES = False
    country = Country.objects.get(code='us')
    publisher = Publisher.objects.create(
        name=PUBLISHER, sort_name=PUBLISHER, country=country,
        year_began=1950, issue_count=41, series_count=5, brand_count=2,
        indicia_publisher_count=3)
    publisher.keywords.add(KEYWORD)
    guest = Publisher.objects.create(name='Guest Publisher',
                                     country=country, year_began=1950)
    indicia_publisher = IndiciaPublisher.objects.create(
        name='Zorn Comic Corp.', parent=publisher, country=country,
        issue_count=159)
    group = BrandGroup.objects.create(name='Zorn A Group', issue_count=12,
                                      parent=publisher)
    guest_group = BrandGroup.objects.create(name='Zorn B Group',
                                            parent=guest)
    emblem = Brand.objects.create(name='Zorn A Emblem', issue_count=17)
    emblem.group.add(group, guest_group)
    _emblem_picture(emblem)
    plain = Brand.objects.create(name='Zorn B Emblem')
    plain.group.add(group)
    for used in (emblem, plain):
        BrandUse.objects.create(publisher=publisher, emblem=used,
                                year_began=1950)
    Printer.objects.create(name='Zorn Printer', country=country,
                           issue_count=7)

    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1950,
        country=country, language=Language.objects.get(code='en'),
        publisher=publisher, is_comics_publication=True, has_issue_title=True)
    stories = []
    for number, fields in enumerate((
            {'title': TITLE},
            {'title': 'Second', 'indicia_pub_not_printed': True},
            {'indicia_publisher': indicia_publisher}), start=1):
        issue = Issue.objects.create(
            series=series, number=str(number), sort_code=number,
            key_date='1950-0%d-00' % number, **fields)
        issue.brand_emblem.add(emblem)
        stories.append(Story.objects.create(
            issue=issue, sequence_number=1,
            type=StoryType.objects.get(name='comic story')))
    Story.objects.filter(id=stories[0].id).update(job_number='Z-154')
    Story.objects.filter(id=stories[1].id).update(
        pencils='Zorn Artist', inks='Zorn Artist & Son')
    StoryCredit.objects.create(
        story=stories[0], creator=_creator_name(CREATOR),
        credit_type=CreditType.objects.get_or_create(
            id=1, defaults={'name': 'script', 'sort_code': 1})[0])
    return {'publisher': publisher.id, 'series': series.id,
            'group': group.id, 'emblem': emblem.id,
            'keyword': quote(KEYWORD)}


def _download(client, user, address, export):
    """Return the header and the rows of the download of a list."""
    # only a logged-in user can download the shown data
    client.force_login(user)
    response = client.get(address, {'_export': export})
    assert response.status_code == 200
    text = response.content.decode()
    if export == 'json':
        rows = json.loads(text)
        return list(rows[0]), rows
    reader = csv.DictReader(io.StringIO(text, newline=''))
    return reader.fieldnames, list(reader)


# the address of each list and what its columns hold, one value per row
LISTS = [
    ('/publisher/name/zorn/',
     {'Publisher': [PUBLISHER], 'Issues': [41], 'Series': [5],
      'Brands': [2], 'Indicia / Colophon Publishers': [3]}),
    ('/indicia_publisher/name/zorn/',
     {INDICIA: ['Zorn Comic Corp.'], 'Parent Publisher': [PUBLISHER],
      'Issues': [159]}),
    ('/publisher/%(publisher)d/indicia_publishers/',
     {INDICIA: ['Zorn Comic Corp.'], 'Issues': [159]}),
    ('/brand_group/name/zorn/',
     {"Publisher's Brand Group": ['Zorn A Group', 'Zorn B Group'],
      'Parent Publisher': [PUBLISHER, 'Guest Publisher'],
      'Issues': [12, 0]}),
    ('/publisher/%(publisher)d/brands/',
     {"Publisher's Brand Group": ['Zorn A Group'], 'Brand Emblems': [2],
      'Issues': [12]}),
    ('/brand_emblem/name/zorn/',
     {'Emblem': ['Yes', None],
      EMBLEM: ['Zorn A Emblem', 'Zorn B Emblem'],
      GROUPS: ['Zorn A Group (%s); Zorn B Group (Guest Publisher)'
               % PUBLISHER, 'Zorn A Group (%s)' % PUBLISHER],
      'Issues': [17, 0]}),
    # a group of the publisher of the list goes without its name
    ('/publisher/%(publisher)d/brand_uses/',
     {'Emblem': ['Yes', None],
      EMBLEM: ['Zorn A Emblem', 'Zorn B Emblem'],
      GROUPS: ['Zorn A Group; Zorn B Group (Guest Publisher)',
               'Zorn A Group'],
      'Issues': [3, 0]}),
    ('/printer/name/zorn/', {'Name': ['Zorn Printer'], 'Issues': [7]}),
    ('/creator/name/zorn/', {'Creator Name': [CREATOR]}),
    ('/publisher/%(publisher)d/creators/', {'Creator Name': [CREATOR]}),
    ('/series/%(series)d/details/creators/', {'Creator Name': [CREATOR]}),
    ('/keyword/name/zorn/', {'Name': [KEYWORD]}),
    ('/keyword/%(keyword)s/',
     {'Tagged Objects': [PUBLISHER]}),
    ('/series/%(series)d/details/',
     {'Title': [TITLE, 'Second', None],
      'Indicia Publisher': ['?', '[none printed]', 'Zorn Comic Corp.']}),
    ('/publisher/%(publisher)d/issues/',
     {'Indicia Publisher': ['?', '[none printed]', 'Zorn Comic Corp.']}),
    ('/brand_group/%(group)d/',
     {'Indicia Publisher': ['?', '[none printed]', 'Zorn Comic Corp.']}),
    ('/brand_emblem/%(emblem)d/',
     {'Indicia Publisher': ['?', '[none printed]', 'Zorn Comic Corp.']}),
    ('/job_number/Z-154/', {'Matched Search': ['Job Number: Z-154']}),
    ('/credit/name/zorn/',
     {'Matched Search':
      ['Pencils: Zorn Artist; Inks: Zorn Artist & Son']}),
]


@pytest.mark.parametrize('export', ['csv', 'json'])
@pytest.mark.parametrize(('address', 'expected'), LISTS,
                         ids=[address for address, _ in LISTS])
def test_download_holds_names_and_numbers(client, django_user_model, catalog,
                                          address, expected, export):
    """Each column holds the text of the page, as stored in the records."""
    user = django_user_model.objects.create_user('list_download_user')

    _, rows = _download(client, user, address % catalog, export)

    if export == 'csv':
        # a CSV file has only text, and nothing for an empty cell
        expected = {column: ['' if value is None else str(value)
                             for value in values]
                    for column, values in expected.items()}
    assert {column: [row[column] for row in rows]
            for column in expected} == expected


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_job_number_download_has_the_columns_of_the_page(
        client, django_user_model, catalog, export):
    """The job number that was searched for stays in its column."""
    user = django_user_model.objects.create_user('list_download_user')
    page = client.get('/job_number/Z-154/')
    shown = [str(column.header) for column in page.context['table'].columns]

    header, rows = _download(client, user, '/job_number/Z-154/', export)

    assert 'Matched Search' in shown
    assert header == shown
    assert [row['Matched Search'] for row in rows] == ['Job Number: Z-154']


def _character_or_group_name(model, name_model, text, language):
    """Create a character or a group with one name and return the name."""
    record = model.objects.create(name=text, sort_name=text,
                                  language=language)
    field = 'character' if model is Character else 'group'
    return name_model.objects.create(name=text, sort_name=text,
                                     is_official_name=True,
                                     **{field: record})


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_character_search_download_keeps_the_lines_of_the_page_apart(
        client, django_user_model, catalog, export):
    """
    The page shows each group on its own line, then the other characters,
    then the feature. The file has "; " between them, as between names.
    """
    user = django_user_model.objects.create_user('list_download_user')
    story = Story.objects.filter(issue__series=catalog['series'],
                                 job_number='').first()
    story.feature = 'Zorn Girl & Co'
    story.save()
    language = story.issue.series.language
    for text in ('A Club', 'B Squad'):
        group = _character_or_group_name(Group, GroupNameDetail, text,
                                         language)
        StoryGroup.objects.create(story=story, group_name=group)
    for text in ('Zorn Girl', 'Second Member', 'Loose Boy'):
        appearance = StoryCharacter.objects.create(
            story=story, character=_character_or_group_name(
                Character, CharacterNameDetail, text, language))
        if text != 'Loose Boy':
            appearance.group_name.add(group)

    _, rows = _download(client, user, '/story_by_character/Zorn Girl/',
                        export)

    # this search lists the sequence once for each of its characters
    assert {row['Matched Search'] for row in rows} == {
        'Characters: A Club; B Squad: Second Member; Zorn Girl; Loose Boy; '
        'Feature: Zorn Girl & Co'}


@pytest.mark.parametrize('export', ['csv', 'json'])
def test_editor_search_download_keeps_both_editing_credits_apart(
        client, django_user_model, catalog, export):
    """The editing of the story and of the issue are two lines of the page."""
    user = django_user_model.objects.create_user('list_download_user')
    story = Story.objects.filter(issue__series=catalog['series'],
                                 job_number='').first()
    Story.objects.filter(id=story.id).update(editing='Zorn Editor')
    Issue.objects.filter(id=story.issue_id).update(editing='Other Editor')

    _, rows = _download(client, user, '/editor/name/Zorn Editor/', export)

    assert [row['Matched Search'] for row in rows] == [
        'Story Editing: Zorn Editor; Issue Editing: Other Editor']
