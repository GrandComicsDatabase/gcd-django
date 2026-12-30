# -*- coding: utf-8 -*-
"""
The genres and their names per language, kept in the tables gcd_genre and
gcd_genre_name, and what the pages of the catalog show of them.

The expected values are a copy of the lists that the program held before
the tables, not the fixtures that fill the tables.
"""

import importlib.util
import re
from html import unescape
from unittest import mock

import pytest

from django.apps import apps
from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import (Feature, FeatureNameDetail, FeatureType, Issue,
                             Publisher, Series, Story, StoryType, support)
from apps.stddata.models import Country, Language

OLD_GENRES = {
    'de': ['Abenteuer',
           'Drama',
           'Humor',
           'Sachgeschichten',
           'Fürsprache',
           'Tier',
           'Anthropomorph',
           'Flieger',
           'Biografie',
           'Auto',
           'Kinder',
           'Verbrechen',
           'Detektive',
           'Familienleben',
           'Erotik',
           'Fantasy',
           'Mode',
           'Historie',
           'Geschichte',
           'Horror/Spannung',
           'Dschungel',
           'Kampfkunst',
           'Mathematik und Naturwissenschaft',
           'Arzt',
           'Militär',
           'Natur',
           'Religion',
           'Liebe',
           'Satire/Parodie',
           'Science-Fiction',
           'Sport',
           'Spionage',
           'Superhelden',
           'Heroische Fantasy',
           'Jugendliche',
           'Krieg',
           'Western'],
    'el': ['περιπέτεια',
           'δραματικό',
           'χιούμορ',
           'όχι μυθοπλασίας',
           '',
           'ζώα',
           'ανθρωπομορφικά ζώα',
           'αεροπορικό',
           'ιογραφικό',
           'αυτοκίνητα',
           'παιδικό',
           'αστυνομικό',
           'μυστήριο-νουάρ',
           'οικιακό',
           'ερωτικό',
           'φαντασία',
           'μόδα',
           'ιστορική φαντασία',
           'ιστορικό',
           'τρόμος-σασπένς',
           'ζούγκλα',
           'πολεμικές τέχνες',
           'φυσική και μαθηματικά',
           'ιατρικό',
           'στρατιωτικό',
           'φύση',
           'θρησκευτικό',
           'αισθηματικό',
           'σάτιρα-παρωδία',
           'επιστημονική φαντασία',
           'αθλητικό',
           'κατασκοπίας',
           'υπερηρωικό',
           'ηρωική φαντασία',
           'νεανικό',
           'πολεμικό',
           'γουέστερν'],
    'en': ['adventure',
           'drama',
           'humor',
           'non-fiction',
           'advocacy',
           'animal',
           'anthropomorphic-funny animals',
           'aviation',
           'biography',
           'car',
           'children',
           'crime',
           'detective-mystery',
           'domestic',
           'erotica',
           'fantasy',
           'fashion',
           'historical',
           'history',
           'horror-suspense',
           'jungle',
           'martial arts',
           'math & science',
           'medical',
           'military',
           'nature',
           'religious',
           'romance',
           'satire-parody',
           'science fiction',
           'sports',
           'spy',
           'superhero',
           'sword and sorcery',
           'teen',
           'war',
           'western-frontier'],
    'es': ['aventura',
           'drama',
           'humor',
           'hechos',
           'propaganda',
           'animales',
           'antropomorfo',
           'aviación',
           'biografía',
           'autos',
           'infantil',
           'crimen',
           'policíaco',
           'doméstico',
           'erótico',
           'fantasía',
           'moda',
           'histórico',
           'historia',
           'terror-suspenso',
           'jungla',
           'artes marciales',
           'científico',
           'medicina',
           'militar',
           'naturaleza',
           'religión',
           'amoroso',
           'sátira-parodia',
           'ciencia ficción',
           'deportes',
           'espionaje',
           'super-héroes',
           'espada y brujería',
           'juvenil',
           'guerra',
           'oeste'],
    'fr': ['aventure',
           'drame',
           'humour',
           'non fictif',
           'juridique',
           'animaux',
           'animaux anthropomorphes drôles',
           'aviation',
           'biographique',
           'automobile',
           'enfants',
           'criminel',
           'polar; policier',
           'domestique',
           'érotique',
           'fantasy',
           'mode',
           'historique',
           'histoire',
           'horreur-suspense',
           'jungle',
           'arts martiaux',
           'mathématiques et sciences',
           'médical',
           'militaire',
           'nature',
           'religieux',
           'roman d\'amour',
           'satire/parodie',
           'science-fiction',
           'sport',
           'espionnage',
           'super-héros',
           'heroic fantasy',
           'adolescents',
           'guerre',
           'western'],
    'it': ['avventura',
           '',
           'umoristico',
           'documentale',
           '',
           'animali',
           '',
           '',
           'biografico',
           '',
           '',
           'nero',
           'poliziesco',
           '',
           'erotico',
           'fantastico',
           '',
           'storico',
           '',
           'orrore',
           'giungla',
           '',
           'scienza',
           '',
           '',
           '',
           'religioso',
           'romantico',
           'satira-parodia',
           'fantascienza',
           'sportive',
           'spionaggio',
           'supereroe',
           '',
           '',
           'guerra',
           ''],
    'nl': ['avontuur',
           'drama',
           'humor',
           'feit',
           'voorspraak',
           'dieren',
           'antropomorfisch',
           'vliegeniers',
           'biografisch',
           'voertuigen',
           'kinderen',
           'misdaad',
           'detective',
           'gezinsleven',
           'erotika',
           'fantasy',
           'mode',
           'historisch',
           'geschiedenis',
           'horror/spanning',
           'jungle',
           'vechtkunst',
           'wetenschap',
           'medisch',
           'militair',
           'natuur',
           'religie',
           'romantiek',
           'satire/parodie',
           'science-fiction',
           'sport',
           'spionage',
           'superhelden',
           'sword-and-sorcery',
           'tiener',
           'oorlog',
           'wilde westen'],
    'no': ['eventyr',
           'drama',
           'humor',
           'fakta',
           '',
           'dyr',
           'antropomorfisme-funny animals',
           'fly',
           'biografi',
           'automobil',
           'barn',
           'krim',
           'detektiv-mysterium',
           '',
           'erotikk',
           'fantasy-overnaturlig',
           'mote',
           'historisk',
           'historie',
           'skrekk',
           'jungel',
           'kampsport',
           'matematikk og vitenskap',
           'legeroman',
           'militær',
           'natur',
           'religion',
           'romantikk',
           'satire-parodi',
           'science fiction',
           'sport',
           'spionasje',
           'superhelt',
           'sword and sorcery',
           'ungdom',
           'krig',
           'western'],
    'pt': ['aventura',
           'drama',
           'humor',
           'não-ficção',
           'direito',
           'animal',
           'antropomorfismo',
           'aviação',
           'biografia',
           'automóvel',
           'infantil',
           'crime',
           'detective-mistério',
           'doméstico',
           'erotismo',
           'fantasia',
           'moda',
           'histórico',
           'história',
           'terror-suspense',
           'selva',
           'artes marciais',
           'matemática e ciência',
           'medicina',
           'militar',
           'natureza',
           'religião',
           'romance',
           'sátira-paródia',
           'ficção científica',
           'desporto',
           'espionagem',
           'super-heróis',
           'espada e feitiçaria',
           'juvenil',
           'guerra',
           'velho oeste'],
}

CODES = OLD_GENRES['en']

# Official_Genres_List of the wiki, Table 1, column "See Also..."
PARENTS = {
    'adventure': ['animal', 'aviation', 'car', 'crime', 'detective-mystery',
                  'fantasy', 'horror-suspense', 'jungle', 'martial arts',
                  'science fiction', 'sports', 'spy', 'superhero',
                  'sword and sorcery', 'war', 'western-frontier'],
    'drama': ['erotica', 'fashion', 'medical', 'romance'],
    'humor': ['anthropomorphic-funny animals', 'children', 'domestic',
              'military', 'satire-parody', 'teen'],
    'non-fiction': ['biography', 'history', 'math & science', 'nature'],
}
WITHOUT_PARENT = {'adventure', 'drama', 'humor', 'non-fiction', 'advocacy',
                  'historical', 'religious'}


def genre_models():
    """Return the models Genre and GenreName, which must exist."""
    models = {model.__name__: model
              for model in apps.get_app_config('gcd').get_models()}
    assert {'Genre', 'GenreName'} <= set(models)
    return models['Genre'], models['GenreName']


def read_again():
    """Forget the kept lists for a while: the next call reads the tables."""
    return mock.patch.object(support, '_genre_lists', None)


def offered_genres(response):
    """Return the (code, label) of the genre checkboxes of a page."""
    assert response.status_code == 200
    return [(unescape(code), unescape(label)) for code, label in re.findall(
      r'name="genre" value="([^"]*)"[^>]*>\n (.*?)</label>',
      response.content.decode())]


def genre_reads(queries):
    """Return the queries that read one of the two tables."""
    return [query['sql'] for query in queries if 'gcd_genre' in query['sql']]


@pytest.fixture
def make_issue(db):
    """Return a function that makes an issue whose sequences have genres."""
    def make(texts, language='en', country='us', feature_genre=None):
        """
        Make one sequence per text, in a series of the language and the
        country; with feature_genre each has a feature of that genre.
        """
        country = Country.objects.get(code=country)
        language = Language.objects.get(code=language)
        publisher = Publisher.objects.create(
          name='Test Publisher', country=country, year_began=1950)
        series = Series.objects.create(
          name='Test Series', sort_name='Test Series', publisher=publisher,
          country=country, language=language, year_began=1950,
          is_comics_publication=True)
        issue = Issue.objects.create(series=series, number='1', sort_code=1,
                                     key_date='1950-01-00')
        comic_story = StoryType.objects.get(name='comic story')
        for number, text in enumerate(texts):
            story = Story.objects.create(
              issue=issue, title='Test Story', type=comic_story, genre=text,
              sequence_number=number, page_count=1, job_number='1')
            if feature_genre is not None:
                feature_type, _ = FeatureType.objects.get_or_create(
                  id=1, defaults={'name': 'feature'})
                feature = Feature.objects.create(
                  name='Test Feature', sort_name='Test Feature', notes='',
                  genre=feature_genre, language=language,
                  feature_type=feature_type)
                story.feature_name.add(FeatureNameDetail.objects.create(
                  feature=feature, name='Test Feature',
                  sort_name='Test Feature', is_official_name=True))
        return issue
    return make


def shown_genres(client, issue):
    """Return the genre text of each sequence on the page of an issue."""
    response = client.get(reverse('show_issue', args=[issue.id]),
                          {'issue_detail': 2})
    assert response.status_code == 200
    return [unescape(text) for text in re.findall(
      r'Genre:</span>([^<]*)<', response.content.decode())]


@pytest.mark.django_db
def test_the_genres_are_those_of_the_old_list_in_its_order():
    """The 37 codes keep their order and have numbers from 1 to 37."""
    genre_model, _ = genre_models()

    assert list(genre_model.objects.values_list('id', 'code')) == \
        list(enumerate(CODES, start=1))
    assert list(genre_model.objects.values_list('sort_code', flat=True)) == \
        list(range(10, 380, 10))
    assert not genre_model.objects.filter(description='').exists()


@pytest.mark.django_db
def test_the_names_are_those_of_the_old_lists():
    """
    Each old name is a row, a missing one is a missing row. English has
    one name per genre: its code, but fantasy-supernatural for fantasy.
    """
    _, name_model = genre_models()
    expected = {(language, code): name
                for language, names in OLD_GENRES.items()
                for code, name in zip(CODES, names) if name}
    expected['en', 'fantasy'] = 'fantasy-supernatural'

    names = {(language, code): name for language, code, name in
             name_model.objects.values_list('language__code', 'genre__code',
                                            'name')}
    assert names == expected
    assert name_model.objects.count() == 277 + 37
    assert len(CODES) * len(OLD_GENRES) - len(names) == 19


@pytest.mark.django_db
def test_the_genres_have_two_levels():
    """The broad genre of the wiki is the parent; no parent has a parent."""
    genre_model, _ = genre_models()
    found = {}
    for code, parent in genre_model.objects.values_list('code',
                                                        'parent__code'):
        found.setdefault(parent, []).append(code)

    assert set(found.pop(None)) == WITHOUT_PARENT
    assert found == PARENTS
    assert not genre_model.objects.filter(parent__parent__isnull=False)\
                                  .exists()


@pytest.mark.django_db
def test_a_name_changed_in_the_table_is_shown_on_the_issue(client,
                                                           make_issue):
    """The page takes the name from the table once the lists are read."""
    _, name_model = genre_models()
    issue = make_issue(['war'], 'de', 'de')
    assert shown_genres(client, issue) == ['Krieg (war)']

    name_model.objects.filter(genre__code='war', language__code='de')\
                      .update(name='Test Name')
    with read_again():
        assert shown_genres(client, issue) == ['Test Name (war)']


@pytest.mark.django_db
def test_the_lists_are_read_once():
    """Two readings take two queries in all, one per table."""
    genre_models()
    with read_again():
        with CaptureQueriesContext(connection) as queries:
            first = support.genre_lists()
            second = support.genre_lists()

    assert len(queries) == 2
    assert second == first
    assert list(first.codes) == CODES
    assert first.names['it']['war'] == 'guerra'
    assert 'drama' not in first.names['it']
    assert 'sv' not in first.names


@pytest.mark.django_db
def test_empty_tables_are_not_kept():
    """Genres loaded after a reading of the empty tables are found."""
    genre_model, name_model = genre_models()
    name_model.objects.all().delete()
    genre_model.objects.update(parent=None)
    genre_model.objects.all().delete()
    with read_again():
        assert not support.genre_lists().codes
        call_command('restore_development_reference_data', verbosity=0)
        assert list(support.genre_lists().codes) == CODES
        assert set(support.genre_lists().names) == set(OLD_GENRES)


@pytest.mark.django_db
def test_genres_without_names_are_not_kept():
    """Names loaded after a reading of genres alone are found."""
    genre_model, name_model = genre_models()
    name_model.objects.all().delete()
    with read_again():
        assert not support.genre_lists().names
        call_command('restore_development_reference_data', verbosity=0)
        assert set(support.genre_lists().names) == set(OLD_GENRES)


@pytest.mark.django_db
def test_an_issue_reads_the_genres_once_whatever_its_sequences(client,
                                                               make_issue):
    """1 and 20 sequences take the same two queries for the genres."""
    genre_models()
    for texts in (['war'], ['war; fantasy'] * 20):
        issue = make_issue(texts, 'it', 'it')
        with read_again():
            with CaptureQueriesContext(connection) as queries:
                assert len(shown_genres(client, issue)) == len(texts)
            assert len(genre_reads(queries)) == 2
            with CaptureQueriesContext(connection) as queries:
                shown_genres(client, issue)
            assert genre_reads(queries) == []


@pytest.mark.django_db
def test_the_search_form_reads_the_genres_only_when_used():
    """
    The import of the search forms makes no query: a first migrate, which
    imports them, runs before the table exists.
    """
    genre_models()
    spec = importlib.util.find_spec('apps.gcd.forms.search')
    module = importlib.util.module_from_spec(spec)
    with read_again():
        with CaptureQueriesContext(connection) as queries:
            spec.loader.exec_module(module)
        assert len(queries) == 0
        with CaptureQueriesContext(connection) as queries:
            choices = module.AdvancedSearch().fields['genre'].choices
            assert [code for code, _label in choices] == CODES
        assert len(genre_reads(queries)) == 2


@pytest.mark.django_db(transaction=True)
def test_the_migration_goes_back_and_forward():
    """Going back removes the two tables, going forward fills them."""
    genre_models()
    tables = {'gcd_genre', 'gcd_genre_name'}
    # an earlier transactional test leaves the reference tables empty, and
    # the names need the languages
    call_command('restore_development_reference_data', verbosity=0)
    loader = MigrationExecutor(connection).loader
    added = next(key for key in loader.graph.nodes if key[0] == 'gcd' and
                 key[1].endswith('_genre'))
    before = [key for key in loader.graph.node_map[added].parents
              if key.key[0] == 'gcd']
    leaves = loader.graph.leaf_nodes()
    try:
        MigrationExecutor(connection).migrate([key.key for key in before])
        assert not tables & set(connection.introspection.table_names())
    finally:
        MigrationExecutor(connection).migrate(leaves)

    assert tables <= set(connection.introspection.table_names())
    genre_model, name_model = genre_models()
    assert list(genre_model.objects.values_list('code', flat=True)) == CODES
    assert name_model.objects.count() == 277 + 37


@pytest.mark.django_db
def test_the_admin_shows_a_genre_and_changes_nothing(client):
    """A superuser sees a genre with its names; no form writes one."""
    genre_model, name_model = genre_models()
    client.force_login(User.objects.create_superuser('some_admin'))
    genre = genre_model.objects.get(code='fantasy')
    change_url = reverse('admin:gcd_genre_change', args=[genre.id])

    page = client.get(reverse('admin:gcd_genre_changelist'))
    assert page.status_code == 200
    assert 'western-frontier' in page.content.decode()
    with CaptureQueriesContext(connection) as queries:
        page = client.get(change_url)
    assert page.status_code == 200
    # one read for all the names, not one for each
    assert sum('stddata_language' in query['sql'] for query in queries) == 1
    html = page.content.decode()
    for text in ('fantasy-supernatural', 'fantastico', 'German',
                 'adventure', 'Works in which magic'):
        assert text in html
    assert 'name="_save"' not in html
    assert 'name="names-0-name"' not in html

    assert client.get(reverse('admin:gcd_genre_add')).status_code == 403
    assert client.post(change_url, {'code': 'other'}).status_code == 403
    delete_url = reverse('admin:gcd_genre_delete', args=[genre.id])
    assert client.post(delete_url, {'post': 'yes'}).status_code == 403
    genre.refresh_from_db()
    assert genre.code == 'fantasy'
    assert name_model.objects.filter(genre=genre).count() == 9


@pytest.mark.django_db
@pytest.mark.parametrize('url', ['/search/advanced/',
                                 '/search/advanced/preview/'])
def test_the_advanced_query_offers_the_codes(client, url):
    """Both pages offer the bare codes, fantasy too, in the old order."""
    assert offered_genres(client.get(url)) == list(zip(CODES, CODES))


@pytest.mark.django_db
@pytest.mark.parametrize('language, country, text, shown', [
    ('en', 'us', 'fantasy', 'fantasy-supernatural'),
    ('en', 'us', 'humor;  fantasy ; sports',
     'humor;  fantasy-supernatural ; sports'),
    ('en', 'us', 'Superhero', 'superhero'),
    ('en', 'us', 'Adventure;Humor', 'adventure;humor'),
    ('en', 'gb', 'humor; sports; math & science; fantasy',
     'humour; sport; maths & science; fantasy-supernatural'),
    ('de', 'de', 'fantasy; war',
     'Fantasy (fantasy-supernatural); Krieg (war)'),
    ('de', 'de', 'Adventure;Humor', 'Abenteuer (adventure); Humor (humor)'),
    ('fr', 'fr', 'detective-mystery', 'polar; policier (detective-mystery)'),
    ('it', 'it', 'western-frontier; war', 'western-frontier; guerra (war)'),
    ('it', 'it', 'humour', 'humour'),
    ('el', 'gr', 'advocacy; war', 'advocacy; πολεμικό (war)'),
    ('sv', 'se', 'Fantasy; war', 'fantasy-supernatural; war'),
    ('ja', 'jp', 'humor', 'humor'),
])
def test_a_shown_genre_is_named_as_before(client, make_issue, language,
                                          country, text, shown):
    """The names of the language, else the English ones, else the text."""
    issue = make_issue([text], language, country)

    assert shown_genres(client, issue) == [shown]


@pytest.mark.django_db
def test_a_genre_of_the_feature_is_added_and_named(client, make_issue):
    """The genres of the feature follow those of the sequence."""
    issue = make_issue(['war'], 'it', 'it', feature_genre='war; fantasy')

    assert shown_genres(client, issue) == [
      'guerra (war); fantastico (fantasy-supernatural)']


@pytest.mark.django_db
def test_a_sequence_without_genre_shows_none(client, make_issue):
    """Without a genre the page has no genre line."""
    assert shown_genres(client, make_issue([''])) == []
