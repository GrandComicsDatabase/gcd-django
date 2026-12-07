"""My Comics offers variants, not "also known as" records, as variants.

Source: the decision "R-L mycomics, API v2, search" of round 2 on #1179
(gcd-pr-testi/cover-indicia/pr-aka/decisione-giro2.md): the "variant
issues" preselection of a series lists variants only; the issue choices
of an item add the variants of its base, not its record ("an item moved
onto the record would point at a redirect"). #1179: "These records are
not variant issues".
"""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.indexer.models import Indexer
from apps.mycomics.forms import CollectionItemForm
from apps.mycomics.models import Collection, CollectionItem, Collector, \
                                 ConditionGradeScale
from apps.stddata.models import Country, Language

VARIANT = 1
ALSO_KNOWN_AS = 2


@pytest.fixture
def issues(db):
    """Second Series holds an issue, its variant, and the record of an
    issue of Test Series; the base of the record has a variant too."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Items'})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Items'})[0]
    publisher = Publisher.objects.create(name='Test Publisher',
                                         country=country, year_began=1990)
    first, second = [Series.objects.create(
        name=name, sort_name=name, year_began=1990, country=country,
        language=language, publisher=publisher, is_comics_publication=True,
        publication_dates='1990')
        for name in ('Test Series', 'Second Series')]
    base = Issue.objects.create(series=first, number='1', sort_code=1)
    base_variant = Issue.objects.create(
        series=first, number='1', sort_code=2, variant_of=base,
        variant_name='Cover B', relation_type=VARIANT)
    own = Issue.objects.create(series=second, number='12', sort_code=12)
    own_variant = Issue.objects.create(
        series=second, number='12', sort_code=13, variant_of=own,
        variant_name='Cover C', relation_type=VARIANT)
    record = Issue.objects.create(series=second, number='34', sort_code=14,
                                  variant_of=base,
                                  relation_type=ALSO_KNOWN_AS)
    return {'base': base, 'base_variant': base_variant, 'own': own,
            'own_variant': own_variant, 'record': record,
            'second': second}


@pytest.fixture
def collector(issues):
    """A logged in collector with one collection."""
    user = User.objects.create_user('test.collector')
    Indexer.objects.create(user=user, country=issues['own'].series.country)
    collector = Collector.objects.create(
        user=user, grade_system=ConditionGradeScale.objects.create(
            name='Test Scale'),
        default_language=issues['own'].series.language)
    collection = Collection.objects.create(collector=collector,
                                           name='Test Collection',
                                           own_used=True)
    return collector, collection


def test_variant_preselection_lists_no_record(client, issues, collector):
    """The "variant issues" of Second Series are its variant only."""
    client.force_login(collector[0].user)

    response = client.get(
        reverse('my_series_issues',
                kwargs={'series_id': issues['second'].id}),
        {'which_issues': 'variant_issues'})

    assert response.status_code == 200
    page = response.content.decode(response.charset)
    assert issues['own_variant'].get_absolute_url() in page
    assert issues['own'].get_absolute_url() not in page
    assert issues['record'].get_absolute_url() not in page


def test_item_choices_offer_variants_not_the_record(issues, collector):
    """An item of the base can move to its variant, not to its record."""
    _, collection = collector
    item = CollectionItem.objects.create(issue=issues['base'], own=False)
    item.collections.add(collection)

    field = CollectionItemForm(collection.collector, instance=item)\
        .fields['issue']

    assert set(field.queryset) == {issues['base'], issues['base_variant']}
