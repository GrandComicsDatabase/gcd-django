# -*- coding: utf-8 -*-
"""The cover box of the detail pages, with and without a cover to show."""

from html.parser import HTMLParser

import pytest
from django.core.management import call_command
from django.urls import reverse

from apps.gcd.models import (Brand, BrandGroup, BrandUse, Character, Cover,
                             Feature, Group, IndiciaPublisher, Issue, Series,
                             Story, StoryArc)

# For each page with a cover box: the name of its url and the keyword of
# the record in the url.
PAGES = (
  ('show_publisher', 'publisher_id'),
  ('show_indicia_publisher', 'indicia_publisher_id'),
  ('show_brand_group', 'brand_group_id'),
  ('show_brand', 'brand_id'),
  ('show_brand_use', 'brand_use_id'),
  ('show_character', 'character_id'),
  ('show_group', 'group_id'),
  ('show_feature', 'feature_id'),
  ('show_story_arc', 'story_arc_id'),
)
PAGE_IDS = [page[0] for page in PAGES]

# The story type of a cover sequence, whose id the views look for.
COVER_SEQUENCE = 6


class _Links(HTMLParser):
    """Collect the links of a page: address, label, text and images."""

    def __init__(self, page):
        """Read `page`."""
        super().__init__()
        self.links = []
        self.inside = False
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        """Open a link, or count an image of the open one."""
        attrs = dict(attrs)
        if tag == 'a' and 'href' in attrs:
            self.links.append({'href': attrs['href'], 'text': '',
                               'label': attrs.get('aria-label'),
                               'images': 0})
            self.inside = True
        elif tag == 'img' and self.inside:
            self.links[-1]['images'] += 1

    def handle_endtag(self, tag):
        """Close the open link."""
        if tag == 'a':
            self.inside = False

    def handle_data(self, data):
        """Add the text of the open link."""
        if self.inside:
            self.links[-1]['text'] += data.strip()


@pytest.fixture
def issue(db):
    """The sample issue, its one sequence a cover sequence, no cover."""
    call_command('seed_development_data')
    Cover.objects.all().delete()
    sequence = Story.objects.get(title__endswith='First Flight Story')
    sequence.type_id = COVER_SEQUENCE
    sequence.save()
    return sequence.issue


@pytest.fixture
def records(issue):
    """For each page, a record that `issue` belongs to."""
    publisher = issue.series.publisher
    indicia_publisher = IndiciaPublisher.objects.create(
      name='Test Indicia Publisher', parent=publisher,
      country=publisher.country)
    brand_group = BrandGroup.objects.create(name='Test Brand Group',
                                            parent=publisher)
    brand = Brand.objects.create(name='Test Emblem')
    brand.group.add(brand_group)
    issue.brand_emblem.add(brand)
    issue.indicia_publisher = indicia_publisher
    issue.save()
    story_arc = StoryArc.objects.create(name='Test Arc', sort_name='Test Arc',
                                        language=issue.series.language)
    issue.story_set.get().story_arc.add(story_arc)
    return {
      'show_publisher': publisher,
      'show_indicia_publisher': indicia_publisher,
      'show_brand_group': brand_group,
      'show_brand': brand,
      'show_brand_use': BrandUse.objects.create(publisher=publisher,
                                                emblem=brand),
      'show_character': Character.objects.get(
        name__endswith='Captain Example'),
      'show_group': Group.objects.get(name__endswith='Example League'),
      'show_feature': Feature.objects.get(name__endswith='] Feature'),
      'show_story_arc': story_arc,
    }


def _links(client, url_name, keyword, record, query=''):
    """The links of the page of `record`."""
    url = reverse(url_name, kwargs={keyword: record.id})
    response = client.get(url + query)
    assert response.status_code == 200
    return _Links(response.content.decode()).links


def _empty(links):
    """The addresses of the links with no text, no image and no label."""
    return [link['href'] for link in links
            if not (link['text'] or link['images'] or link['label'])]


def _assert_cover_and_issue_links(links, issue):
    """The picture leads to the covers of `issue`, its name to `issue`."""
    address = issue.get_absolute_url()
    assert [link['images'] for link in links
            if link['href'] == address + 'cover/4/'] == [1]
    assert issue.full_name() in [
      link['text'].removesuffix(issue.publication_date)
      for link in links if link['href'] == address]


@pytest.mark.parametrize(('url_name', 'keyword'), PAGES, ids=PAGE_IDS)
def test_no_empty_link_without_a_cover(client, records, url_name, keyword):
    """A record without a cover: no link that holds nothing."""
    links = _links(client, url_name, keyword, records[url_name])

    assert _empty(links) == []


@pytest.mark.parametrize(('url_name', 'keyword'), PAGES, ids=PAGE_IDS)
def test_both_links_with_a_cover(client, issue, records, url_name, keyword):
    """A record with a cover: the picture and the issue are links."""
    Cover.objects.create(issue=issue)

    links = _links(client, url_name, keyword, records[url_name])

    _assert_cover_and_issue_links(links, issue)
    assert _empty(links) == []


@pytest.mark.parametrize(('url_name', 'keyword'), PAGES[:4],
                         ids=PAGE_IDS[:4])
def test_no_empty_link_on_the_second_page(client, issue, records, url_name,
                                          keyword):
    """These pages show a cover on their first page only."""
    Cover.objects.create(issue=issue)
    for number in range(100):
        name = 'Test Series %03d' % number
        series = Series.objects.create(
          name=name, sort_name=name, year_began=2024,
          country=issue.series.country, language=issue.series.language,
          publisher=issue.series.publisher)
        Issue.objects.create(
          number='1', series=series, sort_code=0,
          indicia_publisher=issue.indicia_publisher,
        ).brand_emblem.add(records['show_brand'])

    first = _links(client, url_name, keyword, records[url_name])
    second = _links(client, url_name, keyword, records[url_name], '?page=2')

    _assert_cover_and_issue_links(first, issue)
    assert _empty(second) == []


def _gallery_series_links(client, series):
    """The links of the page of `series`, which has a cover gallery."""
    series.has_gallery = True
    series.save()
    return _links(client, 'show_series', 'series_id', series)


def _gallery_links(links, series):
    """The texts of the links to the cover gallery in the cover box."""
    return [link['text'] for link in links
            if link['href'] == series.get_absolute_url() + 'covers'
            and link['text'] == 'Cover Gallery']


def test_series_without_a_cover_links_to_its_gallery_only(client, issue):
    """No cover: no picture link, no empty link, the gallery link stays."""
    links = _gallery_series_links(client, issue.series)

    assert [link for link in links
            if link['href'].endswith('cover/4/')] == []
    assert _empty(links) == []
    assert _gallery_links(links, issue.series) == ['Cover Gallery']


def test_series_with_a_cover_links_to_cover_issue_and_gallery(client, issue):
    """A cover: the picture, the number of its issue and the gallery."""
    Cover.objects.create(issue=issue)

    links = _gallery_series_links(client, issue.series)

    address = issue.get_absolute_url()
    assert len([link for link in links if link['images']
                and link['href'] == address + 'cover/4/']) == 1
    assert issue.display_number in [link['text'] for link in links
                                    if link['href'] == address]
    assert _empty(links) == []
    assert _gallery_links(links, issue.series) == ['Cover Gallery']
