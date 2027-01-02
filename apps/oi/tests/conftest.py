# -*- coding: utf-8 -*-


import pytest

from django.db import models, connections
from django.db.models.signals import post_migrate
from django.contrib.auth.models import Group, User
from taggit.managers import TaggableManager
from django.db.backends.base.schema import BaseDatabaseSchemaEditor

from apps.gcd.models import (
    Creator, CreatorNameDetail, CreditType,
    SeriesPublicationType, SeriesBondType, Issue, StoryType)
from apps.gcd.models.story import CREDIT_TYPES
from apps.stddata.models import Country, Date, Language, Script
from apps.stats.models import CountStats
from apps.indexer.models import Indexer
from apps.gcd.models.gcddata import GcdData
from apps.oi import states
from apps.oi.models import (
    Revision, PublisherRevision, IndiciaPublisherRevision,
    PrinterRevision, IndiciaPrinterRevision,
    BrandGroupRevision, BrandRevision, BrandUseRevision,
    SeriesRevision, SeriesBondRevision, IssueRevision, StoryRevision,
    AwardRevision, CharacterNameDetailRevision, CharacterRevision,
    CreatorNameDetailRevision, CreatorRevision, UniverseRevision,
    Changeset, CTYPES)


@pytest.fixture
def keywords():
    kw = ['Bar', 'bar', 'foo']
    return {
        'list': kw,
        'string': '; '.join(kw),
    }


def make_stats():
    """
    Make the statistics that a commit to the display updates: the totals
    and those of the test country.
    """
    CountStats.objects.init_stats()
    CountStats.objects.init_stats(country=any_country())


def make_stats_after_flush(sender, **kwargs):
    """
    Receive the post_migrate that a flush sends once it has emptied the
    database, and make the totals again. The flush also removed the test
    country, whose statistics any_country() makes with it. Making the
    country here would leave a row in an emptied reference table, and a
    test of another app that flushes, such as the native reset, would
    then skip loading the countries.
    """
    CountStats.objects.init_stats()


@pytest.fixture(scope='session')
def django_db_setup(django_db_setup, django_db_blocker):
    """
    Make the statistics once for the session, and the totals again after
    each flush that sends post_migrate: a transactional test empties the
    database when it ends, and a test after it would find no statistics
    to update.
    A flush with available_apps or serialized_rollback sends none.  The
    data that the migrations load is not made again, so a transactional
    test must not need it.
    """
    with django_db_blocker.unblock():
        make_stats()
    stats = CountStats._meta.app_config
    post_migrate.connect(make_stats_after_flush, sender=stats)
    yield
    post_migrate.disconnect(make_stats_after_flush, sender=stats)


@pytest.fixture
def any_changeset(any_indexer):
    """
    Use this when the state of the changeset is irrelevant.
    """
    # TODO: A better strategy for dealing with changesets in fixtures.
    c = Changeset(state=states.OPEN,
                  indexer=any_indexer,
                  change_type=CTYPES['publisher'])
    c.save()
    return c


@pytest.fixture
def any_adding_changeset(any_indexer):
    """
    Use this when adding new objects, and close when they are added.

    Can be used for multiple object adds as long as by the time the
    test cares about the state, all adds have been committed.  This
    is because each bit of code adding objects should assume that it
    can close the changeset once those objects are added, which means
    that there will be a period where the changeset is closed but
    additional objects still need to be committed.
    """
    # TODO: A better strategy for dealing with changesets in fixtures.
    c = Changeset(state=states.OPEN,
                  indexer=any_indexer,
                  change_type=CTYPES['publisher'])  # CTYPE is arbitrary
    c.save()
    return c


@pytest.fixture
def any_editing_changeset(any_indexer):
    """
    Use this when editing an already-added object.
    """
    # TODO: A better strategy for dealing with changesets in fixtures.
    c = Changeset(state=states.OPEN,
                  indexer=any_indexer,
                  change_type=CTYPES['publisher'])  # CTYPE is arbitrary
    c.save()
    return c


@pytest.fixture
def any_deleting_changeset(any_indexer):
    """
    Use this when deleting an already-added object.
    """
    # TODO: A better strategy for dealing with changesets in fixtures.
    c = Changeset(state=states.OPEN,
                  indexer=any_indexer,
                  change_type=CTYPES['publisher'])  # CTYPE is arbitrary
    c.save()
    return c


@pytest.fixture
def any_variant_adding_changeset(any_indexer):
    """
    Use this when adding a variant.
    """
    # TODO: A better strategy for dealing with changesets in fixtures.
    c = Changeset(state=states.OPEN,
                  indexer=any_indexer,
                  change_type=CTYPES['variant_add'])
    c.save()
    return c


def any_country():
    """
    Return the test country. When it does not exist yet, make it with the
    statistics that a commit to the display updates.
    """
    country, created = Country.objects.get_or_create(code='XZZ',
                                                     name='Test Country')
    if created:
        CountStats.objects.init_stats(country=country)
    return country


@pytest.fixture(name="any_country")
def any_country_fixture():
    return any_country()


@pytest.fixture
def any_language():
    l = Language.objects.get_or_create(code='XZZ', name='Test Language')
    return l[0]


@pytest.fixture
def any_indexer(any_country):
    indexer_user = User.objects.create_user('indexer',
                                            first_name='Dexter',
                                            last_name='Indexer',
                                            email='noreply@comics.org',
                                            password='indexer')
    indexer = Indexer(user=indexer_user,
                      country=any_country)
    indexer.save()

    # We actually want the User object here, but it should have an Indexer
    # attached to act like a normal GCD user.  These tables get collapsed
    # in later versions of Django anyway (no more separate Profile).
    return indexer_user


@pytest.fixture
def editor(any_indexer):
    """An editor who can reserve, approve and look at every page."""
    # promotions of the indexer on approval need the groups of the site
    for name in ('member', 'indexer', 'editor'):
        Group.objects.get_or_create(name=name)
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 10
    any_indexer.indexer.save()
    return any_indexer


@pytest.fixture
def artist():
    """The official name of an artist, for the credits of a sequence."""
    script, _ = Script.objects.get_or_create(
      id=Script.LATIN_PK,
      defaults={'code': 'Latn', 'number': Script.LATIN_PK, 'name': 'Latin'})
    for name, id in CREDIT_TYPES.items():
        CreditType.objects.get_or_create(
          id=id, defaults={'name': name, 'sort_code': id})
    creator = Creator.objects.create(
      gcd_official_name='Some Artist', sort_name='Artist, Some',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    return CreatorNameDetail.objects.create(
      name='Some Artist', sort_name='Artist, Some', creator=creator,
      is_official_name=True, in_script=script)


@pytest.fixture
def publisher_add_values(any_country, keywords):
    return {
        'name': 'Test Publisher',
        'year_began': 1960,
        'year_ended': None,
        'year_began_uncertain': True,
        'year_ended_uncertain': False,
        'notes': 'publisher add notes',
        'url': 'http://whatever.com',
        'keywords': keywords['string'],
        'country': any_country,
    }


@pytest.fixture
def any_added_publisher_rev(any_country, any_adding_changeset,
                            publisher_add_values):
    """
    Returns a newly added publisher using values from any_publisher_add_values.
    """
    pr = PublisherRevision(changeset=any_adding_changeset,
                           **publisher_add_values)
    pr.save()
    return pr


@pytest.fixture
def any_added_publisher(any_added_publisher_rev):
    any_added_publisher_rev.commit_to_display()
    any_added_publisher_rev.changeset.state = states.APPROVED
    any_added_publisher_rev.changeset.save()
    return any_added_publisher_rev.publisher


@pytest.fixture
def indicia_publisher_add_values(any_country, any_added_publisher, keywords):
    return {
        'name': 'Test Indicia Publisher',
        'year_began': 1970,
        'year_ended': 2000,
        'year_began_uncertain': True,
        'year_ended_uncertain': False,
        'notes': 'indicia publisher add notes',
        'url': 'http://indicia.whatever.com',
        'keywords': keywords['string'],
        'country': any_country,
        'is_surrogate': True,
        'parent': any_added_publisher,
    }


@pytest.fixture
def any_added_indicia_publisher_rev(indicia_publisher_add_values,
                                    any_adding_changeset):
    ipr = IndiciaPublisherRevision(changeset=any_adding_changeset,
                                   **indicia_publisher_add_values)
    ipr.save()
    return ipr


@pytest.fixture
def any_added_indicia_publisher(any_added_indicia_publisher_rev):
    any_added_indicia_publisher_rev.commit_to_display()
    any_added_indicia_publisher_rev.changeset.state = states.APPROVED
    any_added_indicia_publisher_rev.changeset.save()
    return any_added_indicia_publisher_rev.indicia_publisher


@pytest.fixture
def printer_add_values(any_country, keywords):
    return {
        'name': 'Test Printer',
        'year_began': 1960,
        'year_ended': None,
        'year_began_uncertain': True,
        'year_ended_uncertain': False,
        'notes': 'printer add notes',
        'url': 'http://whatever.com',
        'keywords': keywords['string'],
        'country': any_country,
    }


@pytest.fixture
def any_added_printer_rev(any_country, any_adding_changeset,
                          printer_add_values):
    """
    Returns a newly added printer using values from any_printer_add_values.
    """
    pr = PrinterRevision(changeset=any_adding_changeset,
                         **printer_add_values)
    pr.save()
    return pr


@pytest.fixture
def any_added_printer(any_added_printer_rev):
    any_added_printer_rev.commit_to_display()
    any_added_printer_rev.changeset.state = states.APPROVED
    any_added_printer_rev.changeset.save()
    return any_added_printer_rev.printer


@pytest.fixture
def indicia_printer_add_values(any_country, any_added_printer, keywords):
    return {
        'name': 'Test Indicia Printer',
        'year_began': 1970,
        'year_ended': 2000,
        'year_began_uncertain': True,
        'year_ended_uncertain': False,
        'notes': 'indicia printer add notes',
        'url': 'http://indicia.whatever.com',
        'keywords': keywords['string'],
        'country': any_country,
        'parent': any_added_printer,
    }


@pytest.fixture
def any_added_indicia_printer_rev(indicia_printer_add_values,
                                  any_adding_changeset):
    ipr = IndiciaPrinterRevision(changeset=any_adding_changeset,
                                 **indicia_printer_add_values)
    ipr.save()
    return ipr


@pytest.fixture
def any_added_indicia_printer(any_added_indicia_printer_rev):
    any_added_indicia_printer_rev.commit_to_display()
    any_added_indicia_printer_rev.changeset.state = states.APPROVED
    any_added_indicia_printer_rev.changeset.save()
    return any_added_indicia_printer_rev.indicia_printer


@pytest.fixture
def brand_group_add_values(any_added_publisher, keywords):
    return {
        'name': 'Test Brand Group',
        'year_began': 1984,
        'year_ended': 1999,
        'year_began_uncertain': False,
        'year_ended_uncertain': True,
        'notes': 'brand group add notes',
        'url': 'http://group.whatever.com',
        'keywords': keywords['string'],
        'parent': any_added_publisher,
    }


@pytest.fixture
def any_added_brand_group_rev1(brand_group_add_values, any_adding_changeset):
    bgr = BrandGroupRevision(changeset=any_adding_changeset,
                             **brand_group_add_values)
    bgr.save()
    return bgr


@pytest.fixture
def any_added_brand_group_rev2(brand_group_add_values, any_adding_changeset):
    # Change a few.  No need to hold on to these as
    # anything that needs to test that something has the
    # right values for a brand group shoudl use rev1
    brand_group_add_values['name'] = ['Other Brand Group']
    brand_group_add_values['year_began'] = 1940
    brand_group_add_values['year_ended_uncertain'] = False
    bgr = BrandGroupRevision(changeset=any_adding_changeset,
                             **brand_group_add_values)
    bgr.save()
    return bgr


@pytest.fixture
def any_added_brand_group1(any_added_brand_group_rev1):
    any_added_brand_group_rev1.commit_to_display()
    any_added_brand_group_rev1.changeset.state = states.APPROVED
    any_added_brand_group_rev1.changeset.save()
    return any_added_brand_group_rev1.brand_group


@pytest.fixture
def any_added_brand_group2(any_added_brand_group_rev2):
    any_added_brand_group_rev2.commit_to_display()
    any_added_brand_group_rev2.changeset.state = states.APPROVED
    any_added_brand_group_rev2.changeset.save()
    return any_added_brand_group_rev2.brand_group


@pytest.fixture
def brand_add_values(keywords):
    return {
        'name': 'Test Brand ',
        'year_began': 1988,
        'year_ended': 1990,
        'year_began_uncertain': False,
        'year_ended_uncertain': False,
        'notes': 'brand add notes',
        'url': 'http://brand.whatever.com',
        'keywords': keywords['string'],
    }


@pytest.fixture
def any_added_brand_rev(brand_add_values, any_adding_changeset,
                        any_added_brand_group1):
    br = BrandRevision(changeset=any_adding_changeset,
                       **brand_add_values)
    br.save()
    br.group.add(*(any_added_brand_group1,))
    return br


@pytest.fixture
def any_added_brand(any_added_brand_rev):
    any_added_brand_rev.commit_to_display()
    any_added_brand_rev.changeset.state = states.APPROVED
    any_added_brand_rev.changeset.save()
    return any_added_brand_rev.brand


@pytest.fixture
def second_brand_same_group(brand_add_values, any_indexer,
                            any_added_brand_group1):
    changeset = Changeset(state=states.OPEN, indexer=any_indexer,
                          change_type=CTYPES['publisher'])
    changeset.save()
    values = dict(brand_add_values)
    values['name'] = 'Second Test Brand'
    br = BrandRevision(changeset=changeset, **values)
    br.save()
    br.group.add(any_added_brand_group1)
    br.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return br.brand


@pytest.fixture
def brand_use_add_values(any_added_publisher, any_added_brand):
    return {
        'publisher': any_added_publisher,
        'emblem': any_added_brand,
        'year_began': 1970,
        'year_ended': 1975,
        'year_began_uncertain': True,
        'year_ended_uncertain': True,
        'notes': 'The contents of these notes are unimportant',
    }


@pytest.fixture
def any_added_brand_use_rev(brand_use_add_values, any_adding_changeset):
    bur = BrandUseRevision(changeset=any_adding_changeset,
                           **brand_use_add_values)
    bur.save()
    return bur


@pytest.fixture
def any_added_brand_use(any_added_brand_use_rev):
    any_added_brand_use_rev.commit_to_display()
    any_added_brand_use_rev.changeset.state = states.APPROVED
    any_added_brand_use_rev.changeset.save()
    return any_added_brand_use_rev.brand_use


@pytest.fixture
def series_add_values(any_country, any_language,
                      any_added_publisher, keywords):
    series_pub_type = SeriesPublicationType.objects \
                                           .get_or_create(name='magazine')[0]

    return {
        'name': 'The Test Series',
        'color': 'full color',
        'dimensions': '7" x 11"',
        'paper_stock': 'newsprint',
        'binding': 'saddle stitched',
        'publishing_format': 'limited series',
        'publication_type': series_pub_type,
        'is_singleton': False,
        'notes': 'blah blah whatever',
        'year_began': 1990,
        'year_ended': None,
        'year_began_uncertain': False,
        'year_ended_uncertain': False,
        'is_current': True,
        'has_barcode': True,
        'has_indicia_frequency': True,
        'has_isbn': True,
        'has_volume': True,
        'has_issue_title': True,
        'has_rating': True,
        'is_comics_publication': True,
        'country': any_country,
        'language': any_language,
        'publisher': any_added_publisher,
        'keywords': keywords['string'],
    }


@pytest.fixture
def any_added_series_rev(any_adding_changeset, series_add_values):
    sr = SeriesRevision(changeset=any_adding_changeset, leading_article=True,
                        **series_add_values)
    sr.save()
    return sr


@pytest.fixture
def any_added_series(any_added_series_rev):
    any_added_series_rev.commit_to_display()
    any_added_series_rev.changeset.state = states.APPROVED
    any_added_series_rev.changeset.save()
    return any_added_series_rev.series


@pytest.fixture
def series_bond_add_values(series_add_values, any_adding_changeset):
    # This does series-only bonds, issue-level bonds to be added later.
    origin_series_values = series_add_values.copy()
    origin_series_values['name'] = 'Origin Series'
    origin_rev = SeriesRevision.objects.create(changeset=any_adding_changeset,
                                               **origin_series_values)
    origin_rev.commit_to_display()

    target_series_values = series_add_values.copy()
    target_series_values['name'] = 'Target Series'
    target_rev = SeriesRevision.objects.create(changeset=any_adding_changeset,
                                               **target_series_values)
    target_rev.commit_to_display()

    any_bond_type = SeriesBondType.objects.get_or_create(name='any type')[0]
    return {
        'origin': origin_rev.source,
        'target': target_rev.source,
        'bond_type': any_bond_type,
        'notes': 'blah blah wahtever',
    }


@pytest.fixture
def any_added_series_bond_rev(series_bond_add_values, any_adding_changeset):
    sbr = SeriesBondRevision(changeset=any_adding_changeset,
                             **series_bond_add_values)
    sbr.save()
    return sbr


@pytest.fixture
def any_added_series_bond(any_added_series_bond_rev):
    any_added_series_bond_rev.commit_to_display()
    any_added_series_bond_rev.changeset.state = states.APPROVED
    any_added_series_bond_rev.changeset.save()
    return any_added_series_bond_rev.series_bond


@pytest.fixture
def issue_add_values(any_adding_changeset, any_country, any_language,
                     any_added_publisher, any_added_indicia_publisher,
                     any_added_indicia_printer, any_added_brand, keywords):
    """
    Add values for a pretty basic issue.  All conditional fields are turned
    on because turning them off produces some strange behavior.
    See https://github.com/GrandComicsDatabase/gcd-django/issues/116
    """
    series_pub_type = SeriesPublicationType.objects \
                                           .get_or_create(name='magazine')[0]
    series_rev = SeriesRevision.objects.create(
        changeset=any_adding_changeset,
        name='Series for Issues',
        year_began=1939,
        publication_type=series_pub_type,
        is_comics_publication=True,
        country=any_country,
        language=any_language,
        publisher=any_added_publisher,
        has_volume=True,
        has_issue_title=True,
        has_indicia_frequency=True,
        has_barcode=True,
        has_isbn=True,
        has_rating=True,
    )
    series_rev.commit_to_display()

    return {
        'number': '42',
        'no_title': True,
        'no_volume': True,
        'series': series_rev.series,
        'indicia_publisher': any_added_indicia_publisher,
        'indicia_printer': any_added_indicia_printer,
        'brand_emblem': any_added_brand,
        'publication_date': 'January 1947',
        'key_date': '1947-01-00',
        'year_on_sale': 1946,
        'month_on_sale': 11,
        'day_on_sale': 23,
        'on_sale_date_uncertain': True,
        'no_isbn': True,
        'no_barcode': True,
        'no_rating': True,
        'indicia_frequency': 'monthly',
        'price': '0.10 USD',
        'page_count': 64,
        'editing': 'Some One',
        'notes': 'These notes are fascinating',
        'keywords': keywords['string'],
    }


@pytest.fixture
def any_added_issue_rev(any_adding_changeset, issue_add_values):
    indicia_printer = issue_add_values.pop('indicia_printer')
    brand = issue_add_values.pop('brand_emblem')
    rev = IssueRevision(changeset=any_adding_changeset, **issue_add_values)
    rev.save()
    rev.indicia_printer.set([indicia_printer,])
    rev.brand_emblem.set([brand,])
    return rev


@pytest.fixture
def any_added_issue(any_added_issue_rev):
    any_added_issue_rev.commit_to_display()
    any_added_issue_rev.changeset.state = states.APPROVED
    any_added_issue_rev.changeset.save()
    return any_added_issue_rev.issue


@pytest.fixture
def variant_add_values(any_added_issue):
    return {
        'variant_of': any_added_issue,
        'variant_name': 'varied variant',
        'series': any_added_issue.series,
        'indicia_publisher': any_added_issue.indicia_publisher,
        'brand_emblem': any_added_issue.brand_emblem.get(),
    }


@pytest.fixture
def any_added_variant_rev(any_variant_adding_changeset, variant_add_values):
    brand = variant_add_values.pop('brand_emblem')
    rev = IssueRevision(changeset=any_variant_adding_changeset,
                        **variant_add_values)
    rev.save()
    rev.brand_emblem.set([brand,])
    return IssueRevision.objects.get(pk=rev.pk)


@pytest.fixture
def any_added_variant(any_added_variant_rev):
    any_added_variant_rev.commit_to_display()
    any_added_variant_rev.changeset.state = states.APPROVED
    any_added_variant_rev.changeset.save()
    return Issue.objects.get(pk=any_added_variant_rev.issue.pk)


@pytest.fixture
def story_add_values(any_added_issue, keywords):
    story_type = StoryType.objects.get(name='comic story')

    return {
        'title': 'Test Story Title',
        'title_inferred': True,
        'issue': any_added_issue,
        'feature': 'Test Feature',
        'type': story_type,
        'sequence_number': 1,
        'page_count': 8,
        'page_count_uncertain': True,
        'script': 'Test Person One',
        'pencils': 'Test Person Two',
        'inks': 'Test Person Three',
        'colors': '',
        'no_colors': True,
        'letters': 'Test Person Four',
        'editing': '',
        'no_editing': True,
        'job_number': '1234',
        'genre': 'something contentious',
        'characters': 'Blah Blah [Whatever]',
        'synopsis': 'Stuff happened.',
        'reprint_notes': 'Not bothering to format this properly.',
        'notes': 'Random extra info',
        'keywords': keywords['string'],
    }


@pytest.fixture
def any_added_story_rev(any_adding_changeset, story_add_values):
    rev = StoryRevision(changeset=any_adding_changeset, **story_add_values)
    rev.save()
    return rev


@pytest.fixture
def any_added_story(any_added_story_rev):
    any_added_story_rev.commit_to_display()
    any_added_story_rev.changeset.state = states.APPROVED
    any_added_story_rev.changeset.save()
    return any_added_story_rev.story


@pytest.fixture
def any_edit_story_rev(any_added_story, any_editing_changeset):
    rev = StoryRevision.clone(data_object=any_added_story,
                              changeset=any_editing_changeset)
    issue_rev = IssueRevision.clone(data_object=any_added_story.issue,
                                    changeset=any_editing_changeset)
    issue_rev.save()
    return rev


@pytest.fixture
def any_added_award_rev(any_adding_changeset):
    return AwardRevision.objects.create(
      changeset=any_adding_changeset, name='Test Award')


@pytest.fixture
def any_added_award(any_added_award_rev):
    any_added_award_rev.commit_to_display()
    any_added_award_rev.changeset.state = states.APPROVED
    any_added_award_rev.changeset.save()
    return any_added_award_rev.award


@pytest.fixture
def any_added_universe_rev(any_adding_changeset):
    return UniverseRevision.objects.create(
      changeset=any_adding_changeset, multiverse='Test Multiverse',
      name='Test Universe', designation='Earth 1')


@pytest.fixture
def any_added_universe(any_added_universe_rev):
    any_added_universe_rev.commit_to_display()
    any_added_universe_rev.changeset.state = states.APPROVED
    any_added_universe_rev.changeset.save()
    return any_added_universe_rev.universe


@pytest.fixture
def any_added_character_rev(any_adding_changeset, any_language):
    """A character with its official name, which is a revision too."""
    rev = CharacterRevision.objects.create(
      changeset=any_adding_changeset, name='Test Hero',
      sort_name='Test Hero', language=any_language)
    CharacterNameDetailRevision.objects.create(
      changeset=any_adding_changeset, character_revision=rev,
      name='Test Hero', sort_name='Test Hero', is_official_name=True)
    return rev


@pytest.fixture
def any_added_character(any_added_character_rev):
    any_added_character_rev.commit_to_display()
    for name in any_added_character_rev.character_name_revisions.all():
        name.commit_to_display()
    any_added_character_rev.changeset.state = states.APPROVED
    any_added_character_rev.changeset.save()
    return any_added_character_rev.character


@pytest.fixture
def any_added_creator_rev(any_adding_changeset, artist):
    """A creator with an official and another name, both revisions too."""
    rev = CreatorRevision.objects.create(
      changeset=any_adding_changeset, gcd_official_name='Test Creator',
      birth_date=Date.objects.create(), death_date=Date.objects.create())
    for name in ('Test Creator', 'Other Name'):
        CreatorNameDetailRevision.objects.create(
          changeset=any_adding_changeset, creator_revision=rev, name=name,
          sort_name=name, in_script=artist.in_script,
          is_official_name=name == 'Test Creator')
    return rev


@pytest.fixture
def any_added_creator(any_added_creator_rev):
    any_added_creator_rev.commit_to_display()
    for name in any_added_creator_rev.cr_creator_names.all():
        name.commit_to_display()
    any_added_creator_rev.changeset.state = states.APPROVED
    any_added_creator_rev.changeset.save()
    return any_added_creator_rev.creator
