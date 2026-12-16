# -*- coding: utf-8 -*-
"""The Issue cell of the lists of sequences and issues links the issue."""

import pytest
from django.urls import reverse

from apps.gcd.models import (CreditType, Issue, Publisher, Series, Story,
                             StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.stddata.models import Country, Date, Language, Script

SCRIPT = 1


def _credited_issue():
    """
    Create an issue with two comic stories credited to one creator: the
    first has the id of the issue, the second another id. Return the
    creator and the issue.
    """
    country = Country.objects.get_or_create(
        code='zc', defaults={'name': 'Testland C'})[0]
    language = Language.objects.get_or_create(
        code='zc', defaults={'name': 'Testish C'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1950)
    series = Series.objects.create(
        name='Test Series', sort_name='Test Series', year_began=1950,
        country=country, language=language, publisher=publisher,
        is_comics_publication=True, has_gallery=False,
        publication_dates='1950')
    issue = Issue.objects.create(number='7', series=series, sort_code=7,
                                 publication_date='1950',
                                 key_date='1950-01-00')
    script = Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0]
    creator = Creator.objects.create(
        gcd_official_name='Some Writer', sort_name='Writer, Some',
        birth_date=Date.objects.create(), death_date=Date.objects.create())
    name = CreatorNameDetail.objects.create(
        name='Some Writer', creator=creator, in_script=script,
        is_official_name=True)
    credit_type = CreditType.objects.get_or_create(
        id=SCRIPT, defaults={'name': 'script', 'sort_code': SCRIPT})[0]
    comic_story = StoryType.objects.get(name='comic story')
    for number, story_id in enumerate([issue.id, issue.id + 1]):
        story = Story.objects.create(id=story_id, issue=issue,
                                     sequence_number=number,
                                     type=comic_story)
        StoryCredit.objects.create(creator=name, story=story,
                                   credit_type=credit_type)
    return creator, issue


def _issue_cells(client, url):
    """Return the rendered Issue cell of each row of the list at the url."""
    response = client.get(url)
    assert response.status_code == 200
    table = response.context['table']
    return [str(row.get_cell('issue')) for row in table.rows]


@pytest.mark.django_db
def test_sequence_with_the_id_of_its_issue(client):
    """
    Each sequence of the creator's list shows its issue, also the one
    whose id is the id of its issue.
    """
    creator, issue = _credited_issue()
    url = reverse('creator_sequences', kwargs={'creator_id': creator.id})

    cells = _issue_cells(client, url)

    assert len(cells) == 2
    for cell in cells:
        assert issue.series.get_absolute_url() in cell
        assert issue.get_absolute_url() in cell
        assert 'Test Series' in cell


@pytest.mark.django_db
def test_issue_list_shows_the_issue(client):
    """The creator's list of issues still shows the issue in its row."""
    creator, issue = _credited_issue()
    url = reverse('creator_issues', kwargs={'creator_id': creator.id})

    cells = _issue_cells(client, url)

    assert len(cells) == 1
    assert issue.series.get_absolute_url() in cells[0]
    assert issue.get_absolute_url() in cells[0]
    assert 'Test Series' in cells[0]
