"""
The rows of the search results read the other records that they show, such
as the series and the publisher of an issue, together for the whole page.
"""
import importlib
import re
from html import unescape

import pytest
from django.conf import settings
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import clear_url_caches
from haystack import connections
from haystack.models import SearchResult

from apps.gcd.models import (
    Award, Brand, BrandGroup, Character, CodeNumberType, Creator,
    CreatorArtInfluence, CreatorMembership, CreatorNonComicWork, Feature,
    FeatureNameDetail, FeatureType, Group, IndiciaPrinter, IndiciaPublisher,
    Issue, NonComicWorkType, Printer, Publisher, PublisherCodeNumber,
    ReceivedAward, School, Series, SeriesPublicationType, Story, StoryArc,
    StoryType, Universe,
)
from apps.gcd.models.character import Multiverse
from apps.mycomics import urls as mycomics_urls
from apps.stddata.models import Country, Date, Language

SEARCH = '/searchNew/?q=x'


class Records:
    """
    Makes the records that a search finds. Each has a country, a language,
    a publisher and so on of its own, so that a page that reads them one by
    one needs more queries with more hits.
    """

    def __init__(self):
        self.made = 0

    def country(self):
        self.made += 1
        return Country.objects.create(code='q%d' % self.made,
                                      name='Country %d' % self.made)

    def language(self):
        self.made += 1
        return Language.objects.create(code='q%d' % self.made,
                                       name='Language %d' % self.made)

    def publisher(self):
        return Publisher.objects.create(name='Publisher', year_began=1950,
                                        country=self.country())

    def series(self):
        return Series.objects.create(
          name='Series', sort_name='Series', year_began=1950,
          publisher=self.publisher(), country=self.country(),
          language=self.language())

    def issue(self, number='1', **fields):
        fields.setdefault('series', self.series())
        return Issue.objects.create(number=number, sort_code=self.made,
                                    publication_date='May 1950', **fields)

    def code(self, issue, number):
        """Give the issue the code that its publisher printed on it."""
        code_type, _ = CodeNumberType.objects.get_or_create(
          pk=1, defaults={'name': 'publisher code'})
        PublisherCodeNumber.objects.create(issue=issue, number=number,
                                           number_type=code_type)
        return issue

    def variant(self, **fields):
        """A variant with a publisher code, unnamed if no name is given."""
        return self.code(self.issue(variant_of=self.issue(), **fields),
                         'V-1')

    def magazine(self):
        """A series with a publication type of its own."""
        series = self.series()
        series.publication_type = SeriesPublicationType.objects.create(
          name='magazine')
        series.save()
        return series

    def story(self, issue=None):
        self.made += 1
        story = Story.objects.create(
          title='Story', sequence_number=0, issue=issue or self.variant(),
          type=StoryType.objects.create(name='type %d' % self.made,
                                        sort_code=1000 + self.made))
        story.feature_name.add(FeatureNameDetail.objects.create(
          feature=self.feature(), name='Feature', sort_name='Feature'))
        return story

    def storyarc(self):
        return StoryArc.objects.create(name='Arc', sort_name='Arc',
                                       language=self.language())

    def feature(self):
        return Feature.objects.create(
          name='Feature', sort_name='Feature', language=self.language(),
          feature_type=FeatureType.objects.create(name='Logo'))

    def universe(self):
        universe = Universe.objects.create(name='Earth', designation='1')
        universe.verse = Multiverse.objects.create(name='Verse',
                                                   mainstream=universe)
        universe.save()
        return universe

    def character(self):
        return Character.objects.create(
          name='Character', sort_name='Character', language=self.language(),
          universe=self.universe())

    def group(self):
        return Group.objects.create(
          name='Group', sort_name='Group', language=self.language(),
          universe=self.universe())

    def indiciapublisher(self):
        return IndiciaPublisher.objects.create(
          name='Indicia', parent=self.publisher(), country=self.country())

    def brand(self):
        return Brand.objects.create(name='Emblem')

    def brandgroup(self):
        return BrandGroup.objects.create(name='Brand',
                                         parent=self.publisher())

    def school(self):
        return School.objects.create(school_name='School')

    def printer(self):
        return Printer.objects.create(name='Printer', country=self.country())

    def indiciaprinter(self):
        return IndiciaPrinter.objects.create(
          name='Printer', country=self.country(), parent=self.printer())

    def award(self):
        return Award.objects.create(name='Award')

    def creator(self):
        return Creator.objects.create(
          gcd_official_name='Creator', sort_name='Creator',
          birth_country=self.country(),
          birth_date=Date.objects.create(year='1901'))

    def creatormembership(self):
        return CreatorMembership.objects.create(
          creator=self.creator(), organization_name='Society')

    def creatorartinfluence(self):
        return CreatorArtInfluence.objects.create(
          creator=self.creator(), influence_link=self.creator())

    def creatornoncomicwork(self):
        return CreatorNonComicWork.objects.create(
          creator=self.creator(), publication_title='Novel',
          work_type=NonComicWorkType.objects.create(type='book'))

    def receivedaward(self, recipient):
        return ReceivedAward.objects.create(
          award=self.award(), award_name='Best',
          content_type=ContentType.objects.get_for_model(recipient),
          object_id=recipient.pk)

    def award_of_series(self):
        return self.receivedaward(self.series())

    def award_of_issue(self):
        return self.receivedaward(self.variant())

    def award_of_story(self):
        return self.receivedaward(self.story())

    def award_of_creator(self):
        return self.receivedaward(self.creator())


# The kinds of results whose row shows something of another record. The row
# of a received award shows its recipient, which is of one of four kinds.
SHOWS_OTHERS = ('series', 'issue', 'story', 'storyarc', 'feature', 'universe',
                'character', 'group', 'publisher', 'indiciapublisher',
                'brandgroup', 'printer', 'indiciaprinter', 'creator',
                'creatorartinfluence', 'award_of_series', 'award_of_issue',
                'award_of_story', 'award_of_creator')
KINDS = SHOWS_OTHERS + ('brand', 'school', 'award', 'creatormembership',
                        'creatornoncomicwork')


@pytest.fixture
def records(db):
    return Records()


@pytest.fixture
def found_languages():
    """The codes of the languages that the search engine counts."""
    return []


@pytest.fixture
def found(monkeypatch, found_languages):
    """
    The (model name, key) pairs that the search engine answers, in their
    order: only the engine is stood in for, all of the site's code runs.
    """
    pairs = []

    def search(self, query_string, **kwargs):
        hits = [SearchResult('gcd', name, str(pk), 1, key_date='9999-99-99')
                for name, pk in pairs]
        fields = {field: [] for field in ('country', 'publisher', 'type',
                                          'feature', 'facet_model_name')}
        fields['language'] = [(code, 1) for code in found_languages]
        return {'hits': len(hits),
                'results': hits[kwargs.get('start_offset') or 0:
                                kwargs.get('end_offset')],
                'facets': {'fields': fields, 'dates': {'date': []},
                           'queries': {}},
                'spelling_suggestion': None}

    backend = type(connections['default'].get_backend())
    monkeypatch.setattr(backend, 'search', search)
    return pairs


def pairs_of(objects):
    return [(obj._meta.model_name, obj.pk) for obj in objects]


def rows(response):
    """The text of each row of the results, the heading left out."""
    assert response.status_code == 200
    table = response.content.decode().split('<tbody>')[1]
    table = table.split('</tbody>')[0]
    return [' '.join(unescape(re.sub(r'<[^>]*>', ' ', row)).split())
            for row in table.split('</tr>')[:-1]]


def queries_of_page(client, url, found, objects):
    """How many queries the page needs when the search finds the objects."""
    found[:] = pairs_of(objects)
    # The first request also reads what the site then keeps in memory.
    client.get(url)
    with CaptureQueriesContext(connection) as queries:
        response = client.get(url)
    assert len(rows(response)) == len(objects)
    return len(queries)


@pytest.mark.parametrize('kind', SHOWS_OTHERS)
def test_queries_do_not_grow_with_the_hits(client, records, found, kind):
    objects = [getattr(records, kind)() for _ in range(12)]

    few = queries_of_page(client, SEARCH, found, objects[:4])

    assert queries_of_page(client, SEARCH, found, objects) == few


def test_queries_do_not_grow_with_hits_of_all_kinds(client, records, found):
    objects = [getattr(records, kind)() for _ in range(4)
               for kind in KINDS]

    few = queries_of_page(client, SEARCH, found, objects[:2 * len(KINDS)])

    assert queries_of_page(client, SEARCH, found, objects) == few


@pytest.mark.parametrize('kind', ['variant', 'magazine'])
def test_queries_do_not_grow_with_names_that_need_more(
        client, records, found, kind):
    """
    The name of an unnamed variant asks for its base issue and that of a
    series for its publication type.
    """
    objects = [getattr(records, kind)() for _ in range(12)]

    few = queries_of_page(client, SEARCH, found, objects[:4])

    assert queries_of_page(client, SEARCH, found, objects) == few


@pytest.mark.parametrize('url', [SEARCH, '/story/name/x/'])
@override_settings(USE_ELASTICSEARCH=True)
def test_queries_do_not_grow_with_the_languages_to_filter_by(
        client, records, found, found_languages, url):
    found[:] = pairs_of([records.story()])
    languages = [records.language() for _ in range(12)]
    languages[0].native_name = 'Own name'
    languages[0].save()

    def queries_with(some):
        found_languages[:] = [language.code for language in some]
        client.get(url)
        with CaptureQueriesContext(connection) as queries:
            page = client.get(url).content.decode()
        assert 'Own name (1)' in page
        for language in some[1:]:
            assert '%s (1)' % language.name in page
        return len(queries)

    few = queries_with(languages[:4])

    assert queries_with(languages) == few


def reload_urls():
    """Build the routes again, as the settings now say."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def my_comics_search(client, db):
    """The address of the search of My Comics, for a signed-in user."""
    client.force_login(User.objects.create_user('collector'))
    with override_settings(MYCOMICS=True):
        reload_urls()
        yield '/mycomics_search/?q=x'
    reload_urls()


@pytest.fixture
def selection_search(client, db):
    """The address of the search for an issue or story to select."""
    user = User.objects.create_user('indexer')
    user.user_permissions.add(Permission.objects.get(
      content_type__app_label='indexer', codename='can_reserve'))
    client.force_login(user)
    session = client.session
    session.update({'key_issue': True, 'key_story': True,
                    'key_items': ['issue', 'story']})
    session.save()
    return '/select_object/key/search_haystack/?q=x'


@pytest.mark.parametrize('page', ['my_comics_search', 'selection_search'])
def test_queries_of_a_selection_do_not_grow_with_the_hits(
        request, client, records, found, page):
    objects = [getattr(records, kind)() for _ in range(6)
               for kind in ('issue', 'story')]
    url = request.getfixturevalue(page)

    few = queries_of_page(client, url, found, objects[:4])

    assert queries_of_page(client, url, found, objects) == few


def test_names_of_issues_in_the_order_of_the_search(client, records, found):
    series = Series.objects.create(
      name='Tales', sort_name='Tales', year_began=1950,
      publisher=records.publisher(), country=records.country(),
      language=records.language())
    plain = records.issue('3', series=series)
    coded = records.code(records.issue('2', series=series), 'A-02')
    two_codes = records.issue('4', series=series)
    for number in ('B-1', 'B-2'):
        records.code(two_codes, number)
    named = records.code(
      records.issue('3', series=series, variant_of=plain,
                    variant_name='Newsstand'), 'C-3')
    unnamed = records.issue('3', series=series, variant_of=plain)
    story = records.story(coded)
    issues = [unnamed, coded, named, story, two_codes, plain]
    found[:] = pairs_of(issues)

    names = [re.search(r'Tales .*', row).group()
             for row in rows(client.get(SEARCH))]

    assert names == [
      'Tales (Publisher, 1950 series) #3 [unnamed variant] (May 1950)',
      'Tales (Publisher, 1950 series) #2 (A-02) (May 1950)',
      'Tales (Publisher, 1950 series) #3 [Newsstand] (C-3) (May 1950)',
      'Tales (Publisher, 1950 series) #2 (A-02) (May 1950))',
      'Tales (Publisher, 1950 series) #4 (May 1950)',
      'Tales (Publisher, 1950 series) #3 (May 1950)']


def test_names_show_only_an_active_publisher_code(client, records, found):
    """Another type of code or a deleted code does not count as a second."""
    issue = records.code(records.issue('5'), 'A-05')
    PublisherCodeNumber.objects.create(
      issue=issue, number='978-1',
      number_type=CodeNumberType.objects.create(name='other code'))
    deleted = records.code(issue, 'A-50').code_number.get(number='A-50')
    deleted.deleted = True
    deleted.save()
    found[:] = pairs_of([issue, records.story(issue)])

    names = [re.search(r'#5.*', row).group()
             for row in rows(client.get(SEARCH))]

    assert names == ['#5 (A-05) (May 1950)', '#5 (A-05) (May 1950))']


def test_recipients_of_awards(client, records, found):
    issue = records.code(records.issue('7'), 'A-07')
    story = records.story(issue)
    # A record that is deleted later stays the recipient of its award.
    deleted = records.series()
    deleted.deleted = True
    deleted.save()
    recipients = [records.creator(), issue, deleted, story]
    found[:] = pairs_of(records.receivedaward(recipient)
                        for recipient in recipients)

    names = [row.split('Award - Best: ')[1]
             for row in rows(client.get(SEARCH))]

    assert names == ['Creator (b. 1901)', 'Series (1950 series) #7',
                     'Series (1950 series)',
                     'Story (Feature) %sno page count' % story.type]


def test_hits_of_deleted_records_are_left_out(client, records, found):
    first, deleted, gone, last = [records.award() for _ in range(4)]
    for award, name in ((first, 'First'), (last, 'Last')):
        award.name = name
        award.save()
    deleted.deleted = True
    deleted.save()
    found[:] = pairs_of([first, deleted, gone, last])
    gone.delete()

    assert rows(client.get(SEARCH)) == ['[AWARD] First', '[AWARD] Last']
