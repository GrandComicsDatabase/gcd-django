"""The top tiers of the credit types, and the type of ballot 382.

Ballots 375, 378 and 382 ask "In the credits table, shall the following
top tiers be added?": Writing, Art, Letters, Editing, and "Publishing and
Business Personnel" as a top tier of its own, separate from Editing
(https://www.comics.org/voting/ballot/382/). The migration gives each of
the 14 credit types of the site the tier of its first role and adds the
credit type "publishing and business". It changes no credit.
"""
import importlib

import pytest

from django.apps import apps as django_apps

from apps.gcd.models import (CreditType, Issue, IssueCredit, Publisher,
                             Series, Story, StoryCredit, StoryType)
from apps.gcd.models.creator import Creator, CreatorNameDetail
from apps.stddata.models import Country, Date, Language, Script

MIGRATION = 'apps.gcd.migrations.0079_credit_type_tier'
# The 14 credit types of the site (table gcd_credit_type), with the tier
# of their first role: script is Writing; pencils, inks, colors and
# painting are Art (ballot 378); letters is Letters; editing is Editing.
SITE_TYPES = [
  (1, 'script', 1, 'Writing'),
  (2, 'pencils', 10, 'Art'),
  (3, 'inks', 20, 'Art'),
  (4, 'colors', 30, 'Art'),
  (5, 'letters', 40, 'Letters'),
  (6, 'editing', 50, 'Editing'),
  (7, 'pencils and inks', 11, 'Art'),
  (8, 'pencils, inks and colors', 13, 'Art'),
  (9, 'painting', 15, 'Art'),
  (10, 'script, pencils, and inks', 2, 'Writing'),
  (11, 'script, pencils, inks, and colors', 3, 'Writing'),
  (12, 'script, pencils, inks, and letters', 4, 'Writing'),
  (13, 'script, pencils, inks, colors, and letters', 5, 'Writing'),
  (14, 'pencils, inks, and letters', 14, 'Art'),
]
NEW_TYPE = (15, 'publishing and business', 60,
            'Publishing and Business Personnel')


def _site_types():
    """Make the 14 credit types as the site has them, without a tier."""
    for type_id, name, sort_code, _tier in SITE_TYPES:
        CreditType.objects.update_or_create(
          id=type_id, defaults={'name': name, 'sort_code': sort_code})


def _credits():
    """
    Make one sequence credit of type script and one issue credit of type
    editing, on an issue of its own.
    """
    country = Country.objects.get_or_create(
      code='zt', defaults={'name': 'Testland T'})[0]
    language = Language.objects.get_or_create(
      code='zt', defaults={'name': 'Testish T'})[0]
    publisher = Publisher.objects.create(
      name='Test Publisher', country=country, year_began=1950)
    series = Series.objects.create(
      name='Test Series', sort_name='Test Series', year_began=1950,
      country=country, language=language, publisher=publisher,
      is_comics_publication=True, has_gallery=False,
      publication_dates='1950')
    issue = Issue.objects.create(number='1', series=series, sort_code=0,
                                 publication_date='1950',
                                 key_date='1950-01-00')
    story = Story.objects.create(
      issue=issue, sequence_number=0,
      type=StoryType.objects.get(name='comic story'))
    name = CreatorNameDetail.objects.create(
      name='Some Editor', in_script=Script.objects.get_or_create(
        id=Script.LATIN_PK,
        defaults={'code': 'Latn', 'number': Script.LATIN_PK,
                  'name': 'Latin'})[0],
      creator=Creator.objects.create(
        gcd_official_name='Some Editor', sort_name='Some Editor',
        birth_date=Date.objects.create()))
    StoryCredit.objects.create(story=story, creator=name, credit_type_id=1)
    IssueCredit.objects.create(issue=issue, creator=name, credit_type_id=6,
                               credit_name='editor')
    return issue, name


def _credit_counts():
    """Return the number of sequence and issue credits of each type."""
    return {type_id: (StoryCredit.objects.filter(
                        credit_type_id=type_id).count(),
                      IssueCredit.objects.filter(
                        credit_type_id=type_id).count())
            for type_id in CreditType.objects.values_list('id', flat=True)}


@pytest.mark.django_db
def test_the_migrated_database_has_the_new_type():
    """
    The test database is made by the migrations: it has the type of
    ballot 382, after editing in the sort order, in its own tier.
    """
    new_type = CreditType.objects.get(id=NEW_TYPE[0])

    assert (new_type.name, new_type.sort_code,
            new_type.get_tier_display()) == NEW_TYPE[1:]


@pytest.mark.django_db
def test_migration_gives_each_type_its_tier_and_changes_no_credit():
    """
    On the 14 types of the site the migration sets the tiers and adds the
    new type; the credits of each type stay as they were.
    """
    migration = importlib.import_module(MIGRATION)
    CreditType.objects.filter(id=NEW_TYPE[0]).delete()
    _site_types()
    _credits()
    before = _credit_counts()

    migration.set_tiers_and_add_type(django_apps, None)

    tiers = {credit_type.id: credit_type.get_tier_display()
             for credit_type in CreditType.objects.all()}
    assert tiers == dict(
      [(type_id, tier) for type_id, _name, _sort, tier in SITE_TYPES] +
      [(NEW_TYPE[0], NEW_TYPE[3])])
    new_type = CreditType.objects.get(id=NEW_TYPE[0])
    assert (new_type.name, new_type.sort_code) == NEW_TYPE[1:3]
    counts = _credit_counts()
    assert counts.pop(NEW_TYPE[0]) == (0, 0)
    assert counts == before


@pytest.mark.django_db
def test_migration_run_twice_adds_the_type_once():
    """A second run finds the new type and makes no second one."""
    migration = importlib.import_module(MIGRATION)
    _site_types()

    migration.set_tiers_and_add_type(django_apps, None)
    migration.set_tiers_and_add_type(django_apps, None)

    assert CreditType.objects.filter(name=NEW_TYPE[1]).count() == 1


@pytest.mark.django_db
def test_reverse_keeps_the_type_while_a_credit_uses_it():
    """
    Going back removes the new type only when no credit uses it, so that
    no credit is deleted with it.
    """
    migration = importlib.import_module(MIGRATION)
    _site_types()
    migration.set_tiers_and_add_type(django_apps, None)
    issue, name = _credits()
    credit = IssueCredit.objects.create(
      issue=issue, creator=name, credit_type_id=NEW_TYPE[0],
      credit_name='publisher')

    migration.remove_added_type(django_apps, None)

    assert CreditType.objects.filter(id=NEW_TYPE[0]).exists()
    assert IssueCredit.objects.filter(id=credit.id).exists()

    # delete() of a credit only marks it deleted; the row itself goes
    IssueCredit.objects.filter(id=credit.id).delete()
    migration.remove_added_type(django_apps, None)

    assert not CreditType.objects.filter(id=NEW_TYPE[0]).exists()


@pytest.mark.django_db
def test_forward_after_a_kept_reverse_gives_the_type_its_tier():
    """
    A reverse that keeps the new type, because a credit uses it, drops
    the tier column; the forward step after it adds the column again,
    empty, and must give the kept type its tier.
    """
    migration = importlib.import_module(MIGRATION)
    _site_types()
    migration.set_tiers_and_add_type(django_apps, None)
    issue, name = _credits()
    IssueCredit.objects.create(
      issue=issue, creator=name, credit_type_id=NEW_TYPE[0],
      credit_name='publisher')
    migration.remove_added_type(django_apps, None)
    # the column added again by the forward step has no value
    CreditType.objects.filter(id=NEW_TYPE[0]).update(tier=None)

    migration.set_tiers_and_add_type(django_apps, None)

    assert CreditType.objects.get(id=NEW_TYPE[0]).get_tier_display() == \
        NEW_TYPE[3]
