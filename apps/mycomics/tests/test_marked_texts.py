"""
The texts of the My Comics pages, and of the My Comics boxes on the issue
and series pages, are marked for translation: with a translation in the
message file, a page asked with ?lang=de shows them in German.
"""
import importlib
import re
from datetime import datetime

import polib
import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.test import Client, override_settings
from django.urls import clear_url_caches, reverse
from django.utils.html import escape
from django.utils.text import capfirst

from apps.gcd.models import Cover, Issue, Publisher, Series, Story, \
                            StoryArc, StoryType
from apps.indexer.models import Indexer
from apps.mycomics import urls as mycomics_urls
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGradeScale, Location, \
                                 PurchaseLocation, ReadingOrder, \
                                 ReadingOrderItem, Subscription
from apps.stddata.models import Country, Language

# Some of the newly marked texts as their msgids, with test translations.
GERMAN = {
    # templates/mycomics
    'Toggle navigation': 'Navigation umschalten',
    'Search...': 'Suche...',
    'Backed by the largest comic database on the planet, my.comics.org '
    'allows you to track your comic collection.':
        'Gestuetzt auf die groesste Comicdatenbank verwaltet my.comics.org '
        'deine Sammlung.',
    'non-public collection': 'nicht oeffentliche Sammlung',
    'Issue added %(date)s': 'Heft hinzugefuegt %(date)s',
    'In: %(collection_link)s': 'Enthalten in: %(collection_link)s',
    'In: %(collection_link)s / %(indexer)s':
        'Enthalten in: %(collection_link)s / %(indexer)s',
    'Subscribe Series For': 'Serie abonnieren fuer',
    'In: %(collection_link)s Also in: %(other_links)s':
        'Enthalten in: %(collection_link)s Auch in: %(other_links)s',
    'I own this comic.': 'Ich besitze dieses Heft.',
    'Sequence Number': 'Laufende Nummer',
    'Issue / Story': 'Heft / Geschichte',
    'Reading List:': 'Leseliste:',
    'provided by <a href="%(url)s">%(name)s</a>':
        'bereitgestellt von <a href="%(url)s">%(name)s</a>',
    'Help': 'Hilfe',
    'Reading Lists': 'Leselisten',
    'is in digital form': 'ist digital',
    'Ongoing series can be <a href="%(url)s">subscribed</a> to a '
    'collection. You can pull issues added to the database since the last '
    'time you did such a pull.':
        'Laufende Serien koennen <a href="%(url)s">abonniert</a> werden.',
    'Owned': 'Im Besitz',
    'Change': 'Aendern',
    'Add This Issue To Collection': 'Heft in eine Sammlung',
    'Issue at www.comics.org': 'Heft auf www.comics.org',
    'Select Issues From This Series': 'Hefte dieser Serie waehlen',
    'without variants': 'ohne Varianten',
    '%(button)s %(which_issues)s to add.':
        '%(button)s Hinzufuegen: %(which_issues)s',
    '%(button)s <span class="ms-1">(without variants) to</span> '
    '%(collections)s':
        '%(button)s In %(collections)s <span class="ms-1">(ohne '
        'Varianten)</span>',
    'Series at www.comics.org': 'Serie auf www.comics.org',
    # apps/mycomics
    'Publication Date': 'Erscheinungsdatum',
    'I own': 'Ich besitze',
    'ownership': 'Besitz',
    'show condition': 'Zustand zeigen',
    'comic is for sale': 'Heft wird verkauft',
    'To use "Default for sale status" the "Show for sale status" needs to '
    'be activated.': 'Erst den Verkaufsstatus zeigen lassen.',
    'This comic is on my want list.': 'Dieses Heft steht auf meiner Liste.',
    'Cover for %(issue)s': 'Titelbild von %(issue)s',
    'Editing Collection': 'Sammlung bearbeiten',
    'Editing Reading List: %(name)s': 'Leseliste bearbeiten: %(name)s',
    "Issue <a href='%(link)s'>%(issue)s</a> was added to your "
    "<b>%(collection)s</b> collection.":
        "Heft <a href='%(link)s'>%(issue)s</a> ist jetzt in der Sammlung "
        "<b>%(collection)s</b>.",
    'Only the owner of a collection can unsubscribe series.':
        'Nur der Besitzer der Sammlung kann Serien abbestellen.',
}
# The help of the page to edit items, with "item" or "items" to fill in.
EDIT_ITEMS_HELP = (
    '<h3>This is new functionality being <b>TESTED</b>.</h3>You can edit the '
    'selected %%(count)d %s from the collection %%(collection)s. You can '
    'change the values of the fields and save them. </p><p>Values already '
    'set for an item will not be changed. <br><b>Only</b> if all items have '
    'the <b>same value</b> for a field, the value of that field is '
    'pre-filled, and changing it will <b>override</b> the value for all '
    'selected items.')
# Singular and plural msgids, then the singular and plural translations.
GERMAN_PLURAL = [
    ('I own %(count)d copy of this comic.',
     'I own %(count)d copies of this comic.',
     'Ich besitze %(count)d Exemplar dieses Hefts.',
     'Ich besitze %(count)d Exemplare dieses Hefts.'),
    ('%(counter)s copy recorded as for sale.',
     '%(counter)s copies recorded as for sale.',
     '%(counter)s Exemplar zum Verkauf erfasst.',
     '%(counter)s Exemplare zum Verkauf erfasst.'),
    ('Tracked in %(total)s collection.',
     'Tracked in %(total)s collections.',
     'In %(total)s Sammlung erfasst.',
     'In %(total)s Sammlungen erfasst.'),
    ('1 to %(count)d of %(count)d issue found that can be selected for '
     'import.',
     '1 to %(count)d of %(count)d issues found that can be selected for '
     'import.',
     'Zum Import: 1 bis %(count)d von %(count)d gefundenen Heft.',
     'Zum Import: 1 bis %(count)d von %(count)d gefundenen Heften.'),
    (EDIT_ITEMS_HELP % 'item', EDIT_ITEMS_HELP % 'items',
     '%(count)d Heft der Sammlung %(collection)s bearbeiten.',
     '%(count)d Hefte der Sammlung %(collection)s bearbeiten.'),
]

# The other marked texts as their msgids. The German message file holds each
# of them as "DE " and the text, see _text().
COLLECTION_LABELS = [
    'collection is public and can be viewed by all',
    'show condition',
    'show acquisition date',
    'show sell data',
    'show location',
    'default location when adding items to this collection',
    'show purchase location',
    'default purchase location when adding items to this collection',
    'show own/want status',
    'default ownership status when adding items to this collection',
    'show read status',
    'show for sale status',
    'default for sale status when adding items to this collection',
    'show signed status',
    'show price paid',
    'show entered market value',
    'show sell price',
    'track digital versions',
    'rate comics',
]
OWN_OR_WANT = ['I own this comic.', 'I want this comic.']
FOR_SALE = ['comic is for sale', 'comic is not for sale']
# The fields posted without their "show" setting and the error they give.
SETTINGS_ERRORS = {
    'own_default':
        'To use "Default ownership status" the "Show own/want status" needs '
        'to be activated.',
    'for_sale_default':
        'To use "Default for sale status" the "Show for sale status" needs '
        'to be activated.',
    'location_default':
        'To use "Default location" the "Show location" needs to be '
        'activated.',
    'purchase_location_default':
        'To use "Default purchase location" the "Show purchase location" '
        'needs to be activated.',
}
RATINGS = ['1 - Poor', '2 - Fair', '3 - Good', '4 - Very Good',
           '5 - Excellent']
READING_LIST_LABELS = ['reading list is public', 'show read status']
READING_LIST_HELP = 'If checked, other users will be able to view this ' \
                    'reading list.'
# a field with two boxes, from and to, has its name in a legend
FILTER_LABELS = {'Year Acquired': 'legend', 'Publication Date': 'legend',
                 'Publisher': 'label', 'Series': 'label'}
FILTER_CHOICES = ['I own', 'I want', 'Yes', 'No']
STATUS_LEGEND = ['Owned', 'Wanted', 'Owned and Wanted', 'In a Collection',
                 'Not in a Collection']
SERIES_BOX_BUTTONS = ['Select Issues From This Series', 'Add All Issues',
                      'Import Issues From File']
SERIES_BOX_CHOICES = ['without variants', 'with variants', 'only variants']
MENU_BAR = ['Help', 'Collections', 'Reading Lists']
HELP_TEXTS = [
    'Comics are organized in collections. Initally two collections exist, '
    'but more can be created using the "Add new"-button on the main page.',
    'To add comics to a collection search inside the database using the '
    'regular search options or the <a href="%(search_url)s">advanced '
    'search</a>. You can select and add comics from search results, from '
    'the series page, and from the issue pages.',
    'Ongoing series can be <a href="%(url)s">subscribed</a> to a '
    'collection. You can pull issues added to the database since the last '
    'time you did such a pull.',
    'You can add a comic several times to a collection, e.g. if you have '
    'several copies, or if you want a second copy.',
    'A collection has several settings which control what additional '
    'information can be stored about a comic in that collection. You can '
    'store the following information',
    'condition, where several grade systems are available',
    'date of acquistion or sale',
    'is owned vs. is wanted',
    'location of storage or purchase',
    'was read, is for sale, or is signed',
    'purchase price, market value, or sell price.',
    'is in digital form',
    'quality rating from 1 (poor) to 5 (excellent)',
    "Items in the default have collection will get the 'own' status per "
    "default, and all items in the default want collection will have the "
    "'want' status. For other collections these will not be set "
    "automatically, but the defaults can be changed accordingly.",
    'One can import existing collection data in two ways',
    'a list of issue numbers per series, one number per line',
    'a cvs-file where each line consists of series name, issue number, '
    'publisher name (optional), language code (optional)',
    'You can download the information of each collection as a csv-file, use '
    'the download button <span class="glyphicon glyphicon-download"></span>.',
    'If a collection is set as public, indicated by <span class="glyphicon '
    'glyphicon-eye-open"></span>, others can view that collection under the '
    'same URL you use, i.e. my.comics.org/collection/&lt;number&gt;/.',
    'Discussion about functionality and bug reports takes mainly place on '
    'the <a href="http://groups.google.com/group/gcd-main">gcd-main</a> '
    'mailing list, via our <a '
    'href="https://www.facebook.com/GrandComicsDatabase/">facebook page and '
    'group</a>, or send us an <a href="mailto:contact@comics.org">e-mail</a>.',
]
LOGIN_TEXTS = [
    'Just search inside the GCD database using the my.comics.org site, '
    'marked by the top bar in red, and select comics from search results to '
    'add to your collection, which includes a possible separation into have '
    'and want lists. Additionally, ongoing series can be subscribed to a '
    'collection, so you can pull new issues into a collection once they are '
    'added to the database. There are some (limited) ways to import existing '
    'collection data, and you will always be able to export your collection '
    'data. Note that you can mark a collection as public and provide view '
    'access to others by giving out the link, for example to distribute your '
    'want or for sale lists.',
    'Click on <i>help</i> above for more details on the capabilities, '
    'including how to store information such as condition, location, or was '
    'read.',
]
LOGIN_DESCRIPTION = (
    'Backed by the Grand Comics Database, the largest database about comics '
    'and their creators on the planet, my.comics.org allows you to track and '
    'manage your comic collection.')
OWNER_ERRORS = {
    'my_issue': 'Only the owner of a collection can add issues to it.',
    'add_to_reading_order':
        'Only the owner of a reading order can add issues to it.',
}
MESSAGES = {
    'all issues added':
        "All issues added to your <a href='%(link)s'>%(collection)s</a> "
        "collection.",
    'no variants': 'no corresponding issues found',
    'nothing to pull': 'No new issues for subscribed series found.',
    'reading list copied':
        "Copy of Reading List <a href='%(link)s'>%(name)s</a> was added as "
        "<a href='%(link_new)s'>%(name_new)s</a> reading order.",
    'story arc added':
        "Story Arc <a href='%(link)s'>%(story_arc)s</a> was added to your "
        "<a href='%(list_link)s'>%(list)s</a> reading order.",
    'issue added to a reading list':
        "Issue <a href='%(link)s'>%(issue)s</a> was added to your "
        "<a href='%(list_link)s'>%(list)s</a> reading order.",
}
REMOVE_FROM_LIST = ('Do you want to remove the issue %(issue)s from the '
                    'reading list %(name)s?')
OTHER_TEXTS = [
    'public collection', 'provided by %(name)s', 'Issues',
    'Editing Collection Items', 'Editing Reading List Item: %(issue)s',
    'Add This Issue To Reading List', 'Issue at my.comics.org',
    'Series at my.comics.org', READING_LIST_HELP,
    'Delete from reading order', REMOVE_FROM_LIST,
]
ALL_TEXTS = {
    *COLLECTION_LABELS, *OWN_OR_WANT, *FOR_SALE, *SETTINGS_ERRORS.values(),
    *RATINGS, *READING_LIST_LABELS, *FILTER_LABELS, *FILTER_CHOICES,
    *STATUS_LEGEND, *SERIES_BOX_BUTTONS, *SERIES_BOX_CHOICES, *MENU_BAR,
    *HELP_TEXTS, *LOGIN_TEXTS, LOGIN_DESCRIPTION, *OWNER_ERRORS.values(),
    *MESSAGES.values(), *OTHER_TEXTS,
}


def _text(lang, msgid, **values):
    """The text that a page shows for the msgid in German or in English."""
    if lang == 'de':
        msgid = GERMAN.get(msgid, 'DE ' + msgid)
    return msgid % values if values else msgid


# The three texts with a number of the My Comics box of the issue page, as
# singular and plural msgids, and their test translations in six languages:
# the Plural-Forms of the language, then the forms of each text in the
# order of its plural rule.
BOX_PLURALS = [
    ('Tracked in %(total)s collection.', 'Tracked in %(total)s collections.'),
    ('I own %(count)d copy of this comic.',
     'I own %(count)d copies of this comic.'),
    ('%(counter)s copy recorded as for sale.',
     '%(counter)s copies recorded as for sale.'),
]
# The plural rule of Serbian: three forms.
SERBIAN_RULE = ('nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && '
                'n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);')
SIX_LANGUAGES = {
    'it': ('nplurals=2; plural=(n != 1);', [
      ('Registrato in %(total)s collezione.',
       'Registrato in %(total)s collezioni.'),
      ('Possiedo %(count)d copia di questo fumetto.',
       'Possiedo %(count)d copie di questo fumetto.'),
      ('%(counter)s copia registrata in vendita.',
       '%(counter)s copie registrate in vendita.')]),
    'de': ('nplurals=2; plural=(n != 1);', [
      ('In %(total)s Sammlung erfasst.', 'In %(total)s Sammlungen erfasst.'),
      ('Ich besitze %(count)d Exemplar dieses Hefts.',
       'Ich besitze %(count)d Exemplare dieses Hefts.'),
      ('%(counter)s Exemplar zum Verkauf erfasst.',
       '%(counter)s Exemplare zum Verkauf erfasst.')]),
    'fr': ('nplurals=2; plural=(n > 1);', [
      ('Suivi dans %(total)s collection.',
       'Suivi dans %(total)s collections.'),
      ('Je possede %(count)d exemplaire de ce comic.',
       'Je possede %(count)d exemplaires de ce comic.'),
      ('%(counter)s exemplaire en vente.',
       '%(counter)s exemplaires en vente.')]),
    'es': ('nplurals=2; plural=(n != 1);', [
      ('Seguido en %(total)s coleccion.', 'Seguido en %(total)s colecciones.'),
      ('Tengo %(count)d ejemplar de este comic.',
       'Tengo %(count)d ejemplares de este comic.'),
      ('%(counter)s ejemplar en venta.',
       '%(counter)s ejemplares en venta.')]),
    'sr': (SERBIAN_RULE, [
      ('Praceno: %(total)s zbirka.', 'Praceno: %(total)s zbirke.',
       'Praceno: %(total)s zbirki.'),
      ('Imam %(count)d primerak ovog stripa.',
       'Imam %(count)d primerka ovog stripa.',
       'Imam %(count)d primeraka ovog stripa.'),
      ('Na prodaju: %(counter)s primerak.',
       'Na prodaju: %(counter)s primerka.',
       'Na prodaju: %(counter)s primeraka.')]),
    'ja': ('nplurals=1; plural=0;', [
      ('%(total)s korekushon de kanri.',),
      ('Kono komikku o %(count)d-satsu motte imasu.',),
      ('%(counter)s-satsu ga urimono desu.',)]),
}
# The numbers shown, and the form that each language takes for each of
# them: French takes the singular for 0 and 1, Serbian has three forms (1
# and 21 / 2 to 4 / 0, 5 to 20), Japanese has one.
COUNTS = (0, 1, 2, 5, 21)
FORMS = {'it': (1, 0, 1, 1, 1), 'de': (1, 0, 1, 1, 1),
         'fr': (0, 0, 1, 1, 1), 'es': (1, 0, 1, 1, 1),
         'sr': (2, 0, 1, 2, 0), 'ja': (0, 0, 0, 0, 0)}


def _reload_urls():
    """Builds the url patterns again from the current settings."""
    importlib.reload(mycomics_urls)
    importlib.reload(importlib.import_module(settings.ROOT_URLCONF))
    clear_url_caches()


@pytest.fixture
def german(settings, tmp_path):
    """
    The German message file holds the test translations; a page asked with
    ?lang=de uses it.
    """
    catalog = polib.POFile()
    catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                        'Plural-Forms': 'nplurals=2; plural=(n != 1);'}
    for msgid in GERMAN.keys() | ALL_TEXTS:
        catalog.append(polib.POEntry(msgid=msgid, msgstr=_text('de', msgid)))
    for msgid, plural, one, other in GERMAN_PLURAL:
        catalog.append(polib.POEntry(msgid=msgid, msgid_plural=plural,
                                     msgstr_plural={0: one, 1: other}))
    folder = tmp_path / 'de' / 'LC_MESSAGES'
    folder.mkdir(parents=True)
    catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path)]


def _collector(name, country, language):
    """A user with an indexer profile and a collector with two collections."""
    user = User.objects.create_user(name)
    Indexer.objects.create(user=user, country=country)
    Collector.objects.create_collector(
      user, default_language=language,
      grade_system=ConditionGradeScale.objects.create(name='Some Scale'))
    return user


@pytest.fixture
def data(db, client, german):
    """
    The logged-in collector has an issue in the default have collection,
    which shows the own/want status, a second collection, a subscription
    and a reading list; another collector has a public reading list. All on
    My Comics.
    """
    country = Country.objects.get_or_create(
      id=942, defaults={'code': 'n8', 'name': 'Testland M'})[0]
    language = Language.objects.get_or_create(
      id=942, defaults={'code': 'n8', 'name': 'Testish M'})[0]
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, is_comics_publication=True,
      is_current=True, publication_dates='1990',
      publisher=Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990))
    issue = Issue.objects.create(number='1', series=series, sort_code=1,
                                 publication_date='1990',
                                 key_date='1990-01-00')
    user = _collector('some.collector', country, language)
    have = user.collector.default_have_collection
    Collection.objects.filter(id=have.id).update(own_used=True)
    item = CollectionItem.objects.create(issue=issue, own=True,
                                         for_sale=True)
    item.collections.add(have)
    Subscription.objects.create(series=series, collection=have,
                                last_pulled=datetime(2026, 1, 2))
    reading_order = ReadingOrder.objects.create(
      collector=user.collector, name='Some Reading List')
    other_user = _collector('other.collector', country, language)
    shared = ReadingOrder.objects.create(collector=other_user.collector,
                                         name='Shared Reading List',
                                         public=True)
    client.force_login(user)
    with override_settings(MYCOMICS=True):
        _reload_urls()
        yield {'series': series, 'issue': issue, 'item': item, 'have': have,
               'other': Collection.objects.create(collector=user.collector,
                                                  name='Some Collection'),
               'reading_order': reading_order, 'shared': shared,
               'reading_item': ReadingOrderItem.objects.create(
                 issue=issue, reading_order=reading_order,
                 sequence_number=1),
               'foreign_subscription': Subscription.objects.create(
                 series=series,
                 collection=other_user.collector.default_have_collection,
                 last_pulled=datetime(2026, 1, 2))}
    _reload_urls()


def _have(data):
    """The keyword arguments of the default have collection."""
    return {'collection_id': data['have'].id}


def _item(data):
    """The keyword arguments of the item in the default have collection."""
    return {'item_id': data['item'].id, 'collection_id': data['have'].id}


# Page name, its keyword arguments, query, the German and the English texts.
PAGES = {
  'collection list': (
    'collections_list', lambda d: {}, '',
    ['>Navigation umschalten<', 'placeholder="Suche..."',
     'title="nicht oeffentliche Sammlung"'],
    ['>Toggle navigation<', 'placeholder="Search..."',
     'title="non-public collection"']),
  'reading lists': (
    'reading_orders_list', lambda d: {}, '',
    ['title="nicht oeffentliche Sammlung"'],
    ['title="non-public collection"']),
  'collection': (
    'view_collection', _have, '',
    ['title="nicht oeffentliche Sammlung"', 'Erscheinungsdatum',
     '>Ich besitze</option>'],
    ['title="non-public collection"', 'Publication Date',
     '>I own</option>']),
  'collection series': (
    'view_collection_series', _have, '',
    ['title="nicht oeffentliche Sammlung"'],
    ['title="non-public collection"']),
  'subscriptions': (
    'subscriptions_collection', _have, '',
    ['>Heft hinzugefuegt 2026-01-02</div>'],
    ['>Issue added 2026-01-02</div>']),
  'item': (
    'view_item', _item, '',
    ['Ich besitze dieses Heft.<br>'],
    ['I own this comic.<br>']),
  'edit item': (
    'edit_item', _item, '', ['>Besitz:</label>'], ['>Ownership:</label>']),
  'reading list item': (
    'view_reading_order_item',
    lambda d: {'item_id': d['reading_item'].id,
               'reading_order_id': d['reading_order'].id}, '',
    ['Enthalten in: <a'], ['In: <a']),
  'edit reading list': (
    'edit_reading_order',
    lambda d: {'reading_order_id': d['reading_order'].id}, '',
    ['Leseliste bearbeiten: Some Reading List', '> Laufende Nummer </th>',
     '> Heft / Geschichte </th>'],
    ['Editing Reading List: Some Reading List', '> Sequence Number </th>',
     '> Issue / Story </th>']),
  'shared reading list': (
    'view_reading_order',
    lambda d: {'reading_order_id': d['shared'].id}, '',
    ['Leseliste: Shared Reading List', 'bereitgestellt von <a href=',
     '>Leselisten</a>'],
    ['Reading List: Shared Reading List', 'provided by <a href=',
     '>Reading Lists</a>']),
  'help': (
    'mycomics_help', lambda d: {}, '',
    ['<li>ist digital</li>', 'Laufende Serien koennen <a href="%s">'
     'abonniert</a> werden.</li>', '>Hilfe</a>'],
    ['<li>is in digital form</li>', 'Ongoing series can be <a href="%s">'
     'subscribed</a> to a collection.', '>Help</a>']),
  'issue': (
    'show_issue', lambda d: {'issue_id': d['issue'].id}, '',
    ['In 1 Sammlung erfasst.', 'Ich besitze 1 Exemplar dieses Hefts.',
     '<br>1 Exemplar zum Verkauf erfasst.', '>Aendern</button>',
     'value="Heft in eine Sammlung"', '>Heft in eine Sammlung</button>',
     '>Heft auf www.comics.org</a>'],
    ['Tracked in 1 collection.', 'I own 1 copy of this comic.',
     '<br>1 copy recorded as for sale.', '>Change</button>',
     'value="Add This Issue To Collection"',
     '>Add This Issue To Collection</button>',
     '>Issue at www.comics.org</a>']),
  'series': (
    'show_series', lambda d: {'series_id': d['series'].id}, '',
    ['value="Hefte dieser Serie waehlen"',
     '>Hefte dieser Serie waehlen</button>', '>ohne Varianten</option>',
     '>Serie auf www.comics.org</a>', '> Im Besitz </td>'],
    ['value="Select Issues From This Series"',
     '>Select Issues From This Series</button>',
     '>without variants</option>', '>Series at www.comics.org</a>',
     '> Owned </td>']),
  'edit collection': (
    'edit_collection', _have, '',
    ['Sammlung bearbeiten', 'Zustand zeigen', 'Heft wird verkauft'],
    ['Editing Collection', 'Show condition', 'comic is for sale']),
  'series issues to select': (
    'my_series_issues', lambda d: {'series_id': d['series'].id},
    '&which_issues=base_issues',
    ['Zum Import: 1 bis 1 von 1 gefundenen Heft.'],
    ['1 to 1 of 1 issue found that can be selected for import.']),
  'foreign subscription': (
    'unsubscribe',
    lambda d: {'subscription_id': d['foreign_subscription'].id}, '',
    ['Nur der Besitzer der Sammlung kann Serien abbestellen.'],
    ['Only the owner of a collection can unsubscribe series.']),
}


@pytest.mark.parametrize('lang', ['de', 'en'])
@pytest.mark.parametrize('page', PAGES)
def test_page_shows_the_marked_texts(client, data, page, lang):
    """The page shows the texts in German with ?lang=de, else in English."""
    name, kwargs, query, german, english = PAGES[page]
    response = client.get(reverse(name, kwargs=kwargs(data)) + '?lang=' +
                          lang + query)
    content = response.content.decode()
    subscribe = reverse('subscriptions_collection', kwargs=_have(data))

    assert response.status_code == 200
    for text in german if lang == 'de' else english:
        assert (text % subscribe if '%s' in text else text) in content


def test_login_page_shows_the_marked_texts(data):
    """The login page of My Comics shows its introduction in German."""
    content = Client().get(reverse('my_login') + '?lang=de').content.decode()

    assert 'Gestuetzt auf die groesste Comicdatenbank verwaltet ' \
           'my.comics.org deine Sammlung.' in content


def test_issue_page_shows_the_want_list_in_german(client, data):
    """The My Comics box of the issue page names the want list."""
    CollectionItem.objects.filter(id=data['item'].id).update(own=False)

    content = client.get(reverse('show_issue',
                                 kwargs={'issue_id': data['issue'].id}) +
                         '?lang=de').content.decode()

    assert 'Dieses Heft steht auf meiner Liste.' in content


def test_collection_settings_error_in_german(client, data):
    """A default for sale status without the for sale status is refused."""
    response = client.post(reverse('edit_collection', kwargs=_have(data)) +
                           '?lang=de', {'name': 'Default have collection',
                                        'for_sale_default': 'True'})

    assert response.status_code == 200
    assert 'Erst den Verkaufsstatus zeigen lassen.' in \
           response.content.decode()


def test_issue_added_message_in_german(client, data):
    """The message names the issue and the collection it went into."""
    response = client.post(reverse('my_issue',
                                   kwargs={'issue_id': data['issue'].id}) +
                           '?lang=de', {'collection_id': data['other'].id})
    shown = [str(message) for message in get_messages(response.wsgi_request)]

    assert response.status_code == 302
    assert shown[-1].endswith(' ist jetzt in der Sammlung '
                              '<b>Some Collection</b>.')


def test_collection_series_cover_in_german(client, data):
    """The cover of a series on the series page of a collection is named
    in German."""
    Cover.objects.create(issue=data['issue'])

    content = client.get(reverse('view_collection_series',
                                 kwargs=_have(data)) +
                         '?lang=de').content.decode()

    assert 'alt="Titelbild von %s"' % data['issue'].full_name() in content


both_languages = pytest.mark.parametrize('lang', ['de', 'en'])


def _open(client, lang, name, kwargs=None, query='', status=200):
    """The page of the route, asked in the language."""
    response = client.get(reverse(name, kwargs=kwargs) + '?lang=' + lang +
                          query)
    assert response.status_code == status
    return response.content.decode()


def _set_have(data, **fields):
    """Sets fields of the default have collection."""
    Collection.objects.filter(id=data['have'].id).update(**fields)


@both_languages
def test_collection_settings_labels(client, data, lang):
    """The collection settings name each setting and the default choices."""
    content = _open(client, lang, 'edit_collection', _have(data))

    for label in COLLECTION_LABELS:
        assert '>%s:</label>' % capfirst(_text(lang, label)) in content
    for choice in OWN_OR_WANT + FOR_SALE:
        assert '%s</label>' % _text(lang, choice) in content


@both_languages
@pytest.mark.parametrize('field', SETTINGS_ERRORS)
def test_collection_settings_errors(client, data, field, lang):
    """A default without its "show" setting is refused with its reason."""
    collector = data['have'].collector
    value = {
      'location_default': lambda: Location.objects.create(
        user=collector, name='Some Shelf').id,
      'purchase_location_default': lambda: PurchaseLocation.objects.create(
        user=collector, name='Some Shop').id}.get(field, lambda: 'True')()

    response = client.post(reverse('edit_collection', kwargs=_have(data)) +
                           '?lang=' + lang,
                           {'name': 'Default have collection', field: value})

    assert response.status_code == 200
    assert escape(_text(lang, SETTINGS_ERRORS[field])) in \
        response.content.decode()


@both_languages
def test_edit_item_choices(client, data, lang):
    """The edit page of an item offers own or want and the five ratings."""
    _set_have(data, rating_used=True)

    content = _open(client, lang, 'edit_item', _item(data))

    for choice in OWN_OR_WANT + RATINGS:
        assert '>%s</option>' % _text(lang, choice) in content


@both_languages
def test_edit_shown_items(client, data, lang):
    """Edit Shown Items has its heading and own or want."""
    content = _open(client, lang, 'edit_collection_items', _have(data))

    assert _text(lang, 'Editing Collection Items') in content
    for choice in OWN_OR_WANT:
        assert '>%s</option>' % _text(lang, choice) in content


@pytest.mark.parametrize('lang, one, two', [
    ('en', EDIT_ITEMS_HELP % 'item', EDIT_ITEMS_HELP % 'items'),
    ('de', *GERMAN_PLURAL[-1][2:]),
])
def test_edit_shown_items_help(client, data, lang, one, two):
    """The help of Edit Shown Items counts one item and two items."""
    for count, text in ((1, one), (2, two)):
        content = _open(client, lang, 'edit_collection_items', _have(data))
        assert '<p>%s</p>' % (text % {
          'count': count, 'collection': 'Default have collection'}) in content
        CollectionItem.objects.create(
          issue=data['issue'], own=True).collections.add(data['have'])


@both_languages
def test_export_columns_keep_their_names(client, data, lang):
    """The file of a collection has the same column names in every
    language, with all the settings of the collection on."""
    _set_have(data, **{field.name: True for field in Collection._meta.fields
                       if field.name.endswith('_used')})

    response = client.get(reverse('export_collection', kwargs=_have(data)) +
                          '?lang=' + lang)
    header = b''.join(response.streaming_content).decode('utf-8-sig')\
        .splitlines()[0]

    assert header.split(',') == [
      'series', 'publisher', 'series year', 'issue', 'grade', 'ownership',
      'acquisition date', 'sell date', 'location', 'purchase location',
      'was read', 'for sale', 'signed', 'price paid', '', 'market value', '',
      'sell price', '', 'description', 'tags', 'isbn', 'barcode']


@both_languages
def test_collection_filter(client, data, lang):
    """The filter of a collection names its fields and their choices."""
    _set_have(data, acquisition_date_used=True, signed_used=True)

    content = _open(client, lang, 'view_collection', _have(data))

    for label, tag in FILTER_LABELS.items():
        assert '>%s:</%s>' % (_text(lang, label), tag) in content
    for choice in FILTER_CHOICES:
        assert '>%s</option>' % _text(lang, choice) in content


@both_languages
def test_reading_list_settings(client, data, lang):
    """The settings of a reading list name each setting."""
    content = _open(client, lang, 'edit_reading_order',
                    {'reading_order_id': data['reading_order'].id})

    for label in READING_LIST_LABELS:
        assert '>%s:</label>' % capfirst(_text(lang, label)) in content
    assert '>%s</' % _text(lang, READING_LIST_HELP) in content


@both_languages
def test_edit_reading_list_item_heading(client, data, lang):
    """The edit page of an item of a reading list names the issue."""
    content = _open(client, lang, 'edit_reading_order_item',
                    {'item_id': data['reading_item'].id,
                     'reading_order_id': data['reading_order'].id})

    assert _text(lang, 'Editing Reading List Item: %(issue)s',
                 issue=data['issue'].full_name()) in content


@both_languages
def test_public_eye(client, data, lang):
    """The eye of a public collection or reading list has its title in the
    lists of both and on the subscriptions page."""
    _set_have(data, public=True)
    ReadingOrder.objects.filter(id=data['reading_order'].id).update(
      public=True)
    eye = 'title="%s"' % _text(lang, 'public collection')

    assert eye in _open(client, lang, 'collections_list')
    assert eye in _open(client, lang, 'reading_orders_list')
    assert eye in _open(client, lang, 'subscriptions_collection',
                        _have(data))


@both_languages
def test_non_public_eye_of_subscriptions(client, data, lang):
    """The subscriptions page titles the eye of a non-public collection."""
    assert 'title="%s"' % _text(lang, 'non-public collection') in \
        _open(client, lang, 'subscriptions_collection', _have(data))


@both_languages
def test_shared_reading_list_for_a_visitor(data, lang):
    """A visitor who is not logged in sees who shares a reading list."""
    content = _open(Client(), lang, 'view_reading_order',
                    {'reading_order_id': data['shared'].id})

    assert _text(lang, 'provided by %(name)s',
                 name=data['shared'].collector.user.indexer) in content


@both_languages
def test_every_help_text(client, data, lang):
    """The help page shows each of its texts."""
    content = _open(client, lang, 'mycomics_help')
    addresses = {'search_url': reverse('advanced_search'),
                 'url': reverse('subscriptions_collection',
                                kwargs=_have(data))}

    for text in HELP_TEXTS:
        assert _text(lang, text, **addresses) in content
    for name in MENU_BAR:
        assert '>%s</a> </li>' % _text(lang, name) in content


@both_languages
def test_login_page_explains_my_comics(data, lang):
    """The login page tells what My Comics is for."""
    content = _open(Client(), lang, 'my_login')

    for text in LOGIN_TEXTS:
        assert _text(lang, text) in content


@both_languages
def test_login_page_description_for_search_engines(data, lang):
    """The head of the login page describes My Comics in the language."""
    content = _open(Client(), lang, 'my_login')

    assert '<meta name="description" content = "%s " />' % _text(
        lang, LOGIN_DESCRIPTION) in content


@both_languages
def test_series_box(client, data, lang):
    """The series page has the legend, the buttons and the choices."""
    content = _open(client, lang, 'show_series',
                    {'series_id': data['series'].id})

    legend = content[content.index('<table class="status">'):]
    legend = legend[:legend.index('</table>')]
    cells = [cell.split('>', 1)[1].split('</td>')[0].strip()
             for cell in legend.split('<td')[1:]]
    assert cells == [_text(lang, text) for text in STATUS_LEGEND]
    for button in SERIES_BOX_BUTTONS:
        assert 'value="%s"' % _text(lang, button) in content
    for choice in SERIES_BOX_CHOICES:
        assert '>%s</option>' % _text(lang, choice) in content


def _box_sentence(content, action, method):
    """
    What the reader reads in the form of the series box, with its button
    as [text] and its list of choices as {name}.
    """
    form = re.search(r'<form (?:action="[^"]*%s"\s+method="%s"|'
                     r'method="%s"\s+action="[^"]*%s")\s*>(.*?)</form>' %
                     (action, method, method, action), content, re.S)[1]
    form = re.sub(r'<button\s[^>]*>(.*?)</button>', r'[\1]', form,
                  flags=re.S)
    form = re.sub(r'<select\s[^>]*name="(\w+)".*?</select>', r'{\1}', form,
                  flags=re.S)
    return ' '.join(re.sub(r'<[^>]*>', '', form).split())


@pytest.mark.parametrize('lang, choose, add_all', [
    ('en', '[Select Issues From This Series] {which_issues} to add.',
     '[Add All Issues] (without variants) to {collection_id}'),
    ('de', '[Hefte dieser Serie waehlen] Hinzufuegen: {which_issues}',
     '[DE Add All Issues] In {collection_id} (ohne Varianten)'),
])
def test_series_box_sentences(client, data, lang, choose, add_all):
    """
    The button, the list of choices and the words around them are one
    sentence, so that a language can put the list where it belongs.
    """
    content = _open(client, lang, 'show_series',
                    {'series_id': data['series'].id})
    action = re.escape(reverse('my_series_issues',
                               kwargs={'series_id': data['series'].id}))

    assert _box_sentence(content, action, 'get') == choose
    assert _box_sentence(content, action, 'POST') == add_all


def test_series_box_lists_the_collections(client, data):
    """
    All issues go to one of the reader's own collections, the one used
    last is chosen, and a name with markup is shown as it is written.
    """
    Collection.objects.filter(id=data['other'].id).update(name='A <b> & B')
    session = client.session
    session['collection_id'] = data['other'].id
    session.save()

    content = _open(client, 'en', 'show_series',
                    {'series_id': data['series'].id})
    box = content[content.index('value="Add All Issues"'):]
    choices = re.findall(
      r'<option value="(\d+)"\s*(selected)?>(.*?)</option>',
      box[:box.index('</select>')])

    collector = data['have'].collector
    assert sorted(choices) == sorted(
      (str(collection.id),
       'selected' if collection.id == data['other'].id else '',
       escape(collection.name))
      for collection in collector.ordered_collections())


@pytest.mark.parametrize('lang, one, other', [
    ('en', '1 to 1 of 1 issue found that can be selected for import.',
     '1 to 2 of 2 issues found that can be selected for import.'),
    ('de', 'Zum Import: 1 bis 1 von 1 gefundenen Heft.',
     'Zum Import: 1 bis 2 von 2 gefundenen Heften.'),
])
def test_issues_to_import_header(client, data, lang, one, other):
    """
    The line above and below the issues to choose from, and the title of
    the page, are one sentence with the number of issues.
    """
    def lines():
        content = _open(client, lang, 'my_series_issues',
                        {'series_id': data['series'].id},
                        '&which_issues=base_issues')
        title = content[content.index('<title>') + 7:
                        content.index('</title>')]
        return [' '.join(line.split()) for line in [title, *re.findall(
          r'<div class="flex-1 font-bold text-lg">(.*?)</div>', content,
          re.S)]]

    assert lines() == ['GCD :: ' + one, one, one]
    Issue.objects.create(number='2', series=data['series'], sort_code=2)
    assert lines() == ['GCD :: ' + other, other, other]


@both_languages
def test_issue_box_reading_list_button(client, data, lang):
    """The box of the issue page adds the issue to a reading list."""
    assert 'value="%s"' % _text(lang, 'Add This Issue To Reading List') in \
        _open(client, lang, 'show_issue', {'issue_id': data['issue'].id})


@both_languages
def test_reading_list_item_in_two_lists(client, data, lang):
    """
    An item in two reading lists of its reader says where it is and where
    it is also, as one sentence with the links to both lists.
    """
    other = ReadingOrder.objects.create(
      collector=data['reading_order'].collector, name='Other List')
    also = ReadingOrderItem.objects.create(
      issue=data['issue'], reading_order=other, sequence_number=1)
    here = {'item_id': data['reading_item'].id,
            'reading_order_id': data['reading_order'].id}

    content = _open(client, lang, 'view_reading_order_item', here)

    assert _text(
      lang, 'In: %(collection_link)s Also in: %(other_links)s',
      collection_link='<a href="%s?page=1">Some Reading List</a>' % reverse(
        'view_reading_order',
        kwargs={'reading_order_id': data['reading_order'].id}),
      other_links='<a href="%s">Other List</a>' % reverse(
        'view_reading_order_item',
        kwargs={'item_id': also.id, 'reading_order_id': other.id})) in content


def test_reading_list_item_separates_the_other_lists(client, data):
    """
    The links to the other reading lists of an item are divided by " / ".
    """
    links = []
    for number, name in enumerate(('Other List', 'Third List'), 1):
        other = ReadingOrder.objects.create(
          collector=data['reading_order'].collector, name=name)
        also = ReadingOrderItem.objects.create(
          issue=data['issue'], reading_order=other, sequence_number=number)
        links.append('<a href="%s">%s</a>' % (
          reverse('view_reading_order_item',
                  kwargs={'item_id': also.id,
                          'reading_order_id': other.id}), name))
    here = {'item_id': data['reading_item'].id,
            'reading_order_id': data['reading_order'].id}

    content = _open(client, 'en', 'view_reading_order_item', here)

    assert ' / '.join(links) in content


@both_languages
def test_reading_list_item_of_another_reader(client, data, lang):
    """
    An item of a public reading list of another reader says in which list
    it is and whose list that is.
    """
    shared = data['shared']
    # the fixture's users have no name, which the sentence has to show
    User.objects.filter(id=shared.collector.user_id).update(
      first_name='Other', last_name='Reader')
    item = ReadingOrderItem.objects.create(
      issue=data['issue'], reading_order=shared, sequence_number=1)

    content = _open(client, lang, 'view_reading_order_item',
                    {'item_id': item.id, 'reading_order_id': shared.id})

    assert _text(
      lang, 'In: %(collection_link)s / %(indexer)s',
      collection_link='<a href="%s?page=1">Shared Reading List</a>' % reverse(
        'view_reading_order', kwargs={'reading_order_id': shared.id}),
      indexer='Other Reader') in content


@both_languages
def test_reading_list_item_delete(client, data, lang):
    """
    The item page of a reading list has a button to delete the item, whose
    dialog asks with the names of the issue and of the list.
    """
    here = {'item_id': data['reading_item'].id,
            'reading_order_id': data['reading_order'].id}

    content = _open(client, lang, 'view_reading_order_item', here)
    dialog = client.get(
      reverse('delete_reading_order_item', kwargs=here) + '?lang=' + lang,
      headers={'HX-Request': 'true'}).content.decode()

    assert re.search(r'>%s\s*</button>'
                     % _text(lang, 'Delete from reading order'), content)
    assert _text(lang, REMOVE_FROM_LIST, issue=data['issue'].full_name(),
                 name='Some Reading List') in dialog


# The submit buttons of the My Comics boxes: the page of the box, the name
# that the form sends and the text, which is also the value it sends.
BOX_SUBMITS = [
    ('show_issue', 'confirm_selection', 'Add This Issue To Collection'),
    ('show_issue', 'confirm_selection', 'Add This Issue To Reading List'),
    ('show_series', 'confirm_selection', 'Subscribe Series For'),
    ('show_series', 'submit', 'Select Issues From This Series'),
    ('show_series', 'confirm_selection', 'Add All Issues'),
    ('show_series', 'import_issues', 'Import Issues From File'),
]


@both_languages
@pytest.mark.parametrize('page, name, msgid', BOX_SUBMITS)
def test_box_button_holds_its_text(client, data, page, name, msgid, lang):
    """
    The button itself holds its text, so that a long translation can go
    to a second line, and sends its name and its value with the form.
    """
    kwargs = {'show_issue': {'issue_id': data['issue'].id},
              'show_series': {'series_id': data['series'].id}}[page]
    text = _text(lang, msgid)

    content = _open(client, lang, page, kwargs)

    assert re.search(
      r'<button\s[^>]*type="submit"\s+name="%s"\s+value="%s"\s*>%s</button>'
      % (name, re.escape(text), re.escape(text)), content)
    assert not re.search(r'<input\s[^>]*value="%s"' % re.escape(text), content)


def _link_addresses(content, label):
    """The addresses of the links of the page that have the label."""
    return re.findall(r'<a\s[^>]*href="([^"]*)"[^>]*>%s</a>' %
                      re.escape(label), content)


@both_languages
def test_boxes_on_www_link_to_my_comics(client, data, lang):
    """On www.comics.org the box of an issue links to the page of that issue
    on my.comics.org, and the box of a series to the page of that series."""
    series = data['series']
    # the ids differ, so that a link with the id of the other record shows
    issue = Issue.objects.create(id=max(series.id, data['issue'].id) + 1,
                                 number='2', series=series, sort_code=2)
    my_comics = settings.SITE_URL.replace('www.', 'my.').rstrip('/')
    with override_settings(MYCOMICS=False):
        _reload_urls()
        issue_page = _open(client, lang, 'show_issue', {'issue_id': issue.id})
        series_page = _open(client, lang, 'show_series',
                            {'series_id': series.id})

    assert _link_addresses(
      issue_page, _text(lang, 'Issue at my.comics.org')) == [
        my_comics + issue.get_absolute_url()]
    assert _link_addresses(
      series_page, _text(lang, 'Series at my.comics.org')) == [
        my_comics + series.get_absolute_url()]


@both_languages
@pytest.mark.parametrize('route', OWNER_ERRORS)
def test_adding_to_the_list_of_another_user(client, data, route, lang):
    """The error page tells that only the owner adds issues."""
    foreign = {'collection_id': data['foreign_subscription'].collection_id,
               'reading_order_id': data['shared'].id}

    response = client.post(
      reverse(route, kwargs={'issue_id': data['issue'].id}) + '?lang=' +
      lang, foreign)

    assert response.status_code == 200
    assert _text(lang, OWNER_ERRORS[route]) in response.content.decode()


@both_languages
def test_selected_issues_heading(client, data, lang):
    """The issues selected on the page of a series come under their
    heading, before they go into a collection."""
    selection = client.get(reverse('my_series_issues', kwargs={
      'series_id': data['series'].id}) + '?which_issues=base_issues')

    response = client.post(
      reverse('process_multiple_selects', kwargs={
        'select_key': selection.context['select_key']}) + '?lang=' + lang,
      {'object_choice': 'issue_%d' % data['issue'].id})
    content = response.content.decode()
    title = content.split('<title>')[1].split('</title>')[0]
    header = content.split('<div class="flex-1 font-bold text-lg">')[1]

    assert response.status_code == 200
    assert title.split() == ['GCD', '::', *_text(lang, 'Issues').split()]
    assert ' '.join(header.split('</div>')[0].split()) == \
        '1 to 1 of 1 issue ' + _text(lang, 'Issues')


def _story_arc(data):
    """A story arc with one story, in the issue of the collector."""
    arc = StoryArc.objects.create(name='Some Arc', sort_name='Some Arc',
                                  language=data['series'].language)
    story_type = StoryType.objects.get_or_create(
      name='comic story', defaults={'sort_code': 942})[0]
    Story.objects.create(issue=data['issue'], title='Some Story',
                         type=story_type, sequence_number=1,
                         page_count=1).story_arc.add(arc)
    return arc


def _message(client, data, case, lang):
    """Does what gives the message; returns the response and the values
    that the message names."""
    issue, series = data['issue'], data['series']
    reading_order = data['reading_order']
    lang = '?lang=' + lang
    in_list = {'reading_order_id': reading_order.id}
    list_values = {'list_link': reading_order.get_absolute_url(),
                   'list': reading_order.name}
    my_series = reverse('my_series_issues', kwargs={'series_id': series.id})
    if case == 'all issues added':
        return client.post(my_series + lang, {
          'confirm_selection': 'Add All Issues',
          'collection_id': data['other'].id}), {
            'link': data['other'].get_absolute_url(),
            'collection': data['other'].name}
    if case == 'no variants':
        return client.get(my_series + lang +
                          '&which_issues=variant_issues'), {}
    if case == 'nothing to pull':
        return client.get(reverse('subscribed_into_collection',
                                  kwargs=_have(data)) + lang), {}
    if case == 'reading list copied':
        response = client.get(reverse('copy_reading_order', kwargs=in_list) +
                              lang)
        copy = ReadingOrder.objects.get(name='Copy of Some Reading List')
        return response, {'link': reading_order.get_absolute_url(),
                          'name': reading_order.name,
                          'link_new': copy.get_absolute_url(),
                          'name_new': copy.name}
    if case == 'story arc added':
        arc = _story_arc(data)
        return client.post(
          reverse('add_story_arc_to_reading_order',
                  kwargs={'story_arc_id': arc.id}) + lang, in_list), {
            'link': arc.get_absolute_url(), 'story_arc': str(arc),
            **list_values}
    response = client.post(reverse('add_to_reading_order', kwargs={
      'issue_id': issue.id}) + lang, in_list)
    added = reading_order.items.order_by('id').last()
    return response, {'link': added.get_absolute_url(reading_order),
                      'issue': str(issue), **list_values}


@both_languages
@pytest.mark.parametrize('case', MESSAGES)
def test_message_on_the_next_page(client, data, case, lang):
    """The page after the action tells what was done, or why nothing was."""
    response, values = _message(client, data, case, lang)
    assert response.status_code == 302

    page = client.get(response.url + '?lang=' + lang)

    assert page.status_code == 200
    assert _text(lang, MESSAGES[case], **values) in page.content.decode()


@pytest.fixture
def six_languages(settings, tmp_path, german):
    """
    Message files of six languages, each with its plural rule, hold the test
    translations of the three texts with a number of the issue page box.
    """
    for lang, (plural_forms, texts) in SIX_LANGUAGES.items():
        catalog = polib.POFile()
        catalog.metadata = {'Content-Type': 'text/plain; charset=UTF-8',
                            'Plural-Forms': plural_forms}
        for (msgid, plural), forms in zip(BOX_PLURALS, texts):
            catalog.append(polib.POEntry(msgid=msgid, msgid_plural=plural,
                                         msgstr_plural=dict(enumerate(forms))))
        folder = tmp_path / 'six' / lang / 'LC_MESSAGES'
        folder.mkdir(parents=True)
        catalog.save_as_mofile(str(folder / 'django.mo'))
    settings.LOCALE_PATHS = [str(tmp_path / 'six')]
    settings.LANGUAGES = list(settings.LANGUAGES) + [
      ('fr', 'French'), ('es', 'Spanish'), ('sr', 'Serbian'),
      ('ja', 'Japanese')]


@pytest.mark.parametrize('lang', SIX_LANGUAGES)
def test_issue_page_box_numbers_in_six_languages(client, data, six_languages,
                                                 lang):
    """
    For 0, 1, 2, 5 and 21 items, the box shows each text with a number in
    the form that the plural rule of the language takes for that number.
    """
    issue = data['issue']
    url = reverse('show_issue', kwargs={'issue_id': issue.id})
    texts = SIX_LANGUAGES[lang][1]
    for count, form in zip(COUNTS, FORMS[lang]):
        CollectionItem.objects.filter(issue=issue).delete()
        Collection.objects.filter(name__startswith='Box ').delete()
        for number in range(count):
            # the box counts collections, so each copy has its own
            box = Collection.objects.create(
              collector=data['have'].collector, name='Box %d' % number)
            item = CollectionItem.objects.create(issue=issue, own=True,
                                                 for_sale=True)
            item.collections.add(box)
        content = client.get(url + '?lang=' + lang).content.decode()
        expected = [texts[0][form] % {'total': count}]
        if count:
            # without items the box shows neither the copies nor those for sale
            expected += [texts[1][form] % {'count': count},
                         texts[2][form] % {'counter': count}]

        for text in expected:
            assert text in content, (lang, count, text)
