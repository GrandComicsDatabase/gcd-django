# -*- coding: utf-8 -*-
"""
Grouped querysets need the model's default ordering cleared, or Django folds
those fields into the GROUP BY and the counts come out wrong — hence the
.order_by() in reset_series_issue_count_cache, which rebuilds the cached
Series.issue_count.
"""

import pytest

from apps.gcd.models import (
    Brand, BrandGroup, IndiciaPublisher, Issue, Publisher, Series)
from apps.gcd.models.publisher import IndiciaPrinter, Printer
from apps.stats.models import CountStats
from apps.stddata.models import Country, Language
from scripts.reset_stats import (
    main, reset_publisher_series_issue_count_cache,
    reset_series_issue_count_cache)


@pytest.fixture
def two_series(db):
    country, _ = Country.objects.get_or_create(
        code='zz', defaults={'name': 'Zedland'})
    language, _ = Language.objects.get_or_create(
        code='zz', defaults={'name': 'Zedish'})
    publisher = Publisher.objects.create(
        name='Stats Publishing', country=country, year_began=1990)

    def series(name):
        return Series.objects.create(
            name=name, sort_name=name, year_began=1990, country=country,
            language=language, publisher=publisher,
            is_comics_publication=True, has_gallery=False)

    return series('Alpha'), series('Beta')


def _issue(series, sort_code, **kwargs):
    return Issue.objects.create(
        number=str(sort_code), series=series, sort_code=sort_code,
        **kwargs)


@pytest.mark.django_db
def test_rebuild_counts_base_and_cross_series_variants(two_series):
    alpha, beta = two_series
    base = _issue(alpha, 1)
    _issue(alpha, 2)                    # second base issue: counted
    _issue(alpha, 3, variant_of=base)   # same-series variant: not counted
    _issue(beta, 1, variant_of=base)    # cross-series variant: counted
    _issue(beta, 2, deleted=True)       # deleted: not counted

    # Corrupt the cached counts; the rebuild must repair them.
    Series.objects.update(issue_count=99)

    reset_series_issue_count_cache()

    alpha.refresh_from_db()
    beta.refresh_from_db()
    assert alpha.issue_count == 2
    assert beta.issue_count == 1


@pytest.mark.django_db
def test_rebuild_zeroes_series_without_issues(two_series):
    alpha, _ = two_series
    Series.objects.update(issue_count=7)

    reset_series_issue_count_cache()

    alpha.refresh_from_db()
    assert alpha.issue_count == 0


@pytest.mark.django_db
def test_main_rebuilds_countstats(two_series):
    CountStats.objects.all().delete()

    main()

    assert CountStats.objects.exists()


def _series_like(other, name, **kwargs):
    """Create a series with the country and language of another one."""
    return Series.objects.create(
        name=name, sort_name=name, year_began=1990, country=other.country,
        language=other.language, has_gallery=False, **kwargs)


@pytest.mark.django_db
def test_recount_publisher_series_and_issues(two_series):
    """
    Each publisher gets what the approvals add up: its series that are
    not deleted, and the base issues of those that are comics publications.
    """
    alpha, beta = two_series
    publisher = alpha.publisher
    gamma = _series_like(alpha, 'Gamma', publisher=publisher,
                         is_comics_publication=False)
    _series_like(alpha, 'Delta', publisher=publisher,
                 is_comics_publication=True, deleted=True)
    base = _issue(alpha, 1)
    _issue(alpha, 2)                    # base issue: counted
    _issue(alpha, 3, variant_of=base)   # same-series variant: not counted
    _issue(alpha, 4, deleted=True)      # deleted: not counted
    _issue(beta, 1)                     # base issue: counted
    _issue(beta, 2, variant_of=base)    # cross-series variant: not counted
    _issue(gamma, 1)                    # not a comics publication
    other = Publisher.objects.create(
        name='Other Publishing', country=alpha.country, year_began=1990)
    _issue(_series_like(alpha, 'Epsilon', publisher=other,
                        is_comics_publication=True), 1)

    # Corrupt the cached counts; the recount must repair them.
    Publisher.objects.update(series_count=99, issue_count=99)

    reset_publisher_series_issue_count_cache()

    publisher.refresh_from_db()
    other.refresh_from_db()
    assert (publisher.series_count, publisher.issue_count) == (3, 3)
    assert (other.series_count, other.issue_count) == (1, 1)
    # The same totals as the stat_counts() that the approvals add up.
    counts = [series.stat_counts() for series in publisher.series_set.all()]
    assert publisher.series_count == sum(
        c.get('series', 0) + c.get('publisher series', 0) for c in counts)
    assert publisher.issue_count == sum(c.get('issues', 0) for c in counts)


@pytest.mark.django_db
def test_recount_zeroes_publisher_without_series(two_series):
    """A publisher without series gets 0 for both counts."""
    alpha, _ = two_series
    empty = Publisher.objects.create(
        name='Empty Publishing', country=alpha.country, year_began=1990)
    Publisher.objects.update(series_count=7, issue_count=7)

    reset_publisher_series_issue_count_cache()

    empty.refresh_from_db()
    assert (empty.series_count, empty.issue_count) == (0, 0)


@pytest.mark.django_db
def test_recount_publisher_indicia_publishers(two_series):
    """The number of indicia publishers leaves the deleted ones out."""
    publisher = two_series[0].publisher
    for deleted in (False, False, True):
        IndiciaPublisher.objects.create(
            name='Stats Press', parent=publisher, country=publisher.country,
            deleted=deleted)
    Publisher.objects.update(indicia_publisher_count=99)

    reset_publisher_series_issue_count_cache()

    publisher.refresh_from_db()
    assert publisher.indicia_publisher_count == 2


@pytest.fixture
def names(two_series):
    """Two records of each kind that an issue names, in lists by kind."""
    publisher = two_series[0].publisher
    country = publisher.country
    groups = [BrandGroup.objects.create(name=name, parent=publisher)
              for name in ('Group 1', 'Group 2')]
    brands = [Brand.objects.create(name=name)
              for name in ('Emblem 1', 'Emblem 2')]
    for brand in brands:
        brand.group.add(groups[0])
    printer = Printer.objects.create(name='Printer', country=country)
    return {
        IndiciaPublisher: [IndiciaPublisher.objects.create(
            name=name, parent=publisher, country=country)
            for name in ('Press 1', 'Press 2')],
        BrandGroup: groups,
        Brand: brands,
        Printer: [printer, Printer.objects.create(name='Unused',
                                                  country=country)],
        IndiciaPrinter: [IndiciaPrinter.objects.create(
            name=name, parent=printer, country=country)
            for name in ('Works 1', 'Works 2')],
    }


def _naming(issue, names, both=False):
    """Let issue name the first record of each kind, or both of them."""
    for kind, field in ((Brand, 'brand_emblem'),
                        (IndiciaPrinter, 'indicia_printer')):
        getattr(issue, field).set(names[kind][:2 if both else 1])
    issue.indicia_publisher = names[IndiciaPublisher][0]
    issue.save()
    return issue


@pytest.mark.django_db
def test_recount_brands_indicia_publishers_and_printers(two_series, names):
    """
    Each gets the base issues of comics publications that name it.  An
    issue that names two emblems of a group, or two indicia printers of a
    printer, counts once for the group and for the printer.
    """
    alpha, _ = two_series
    gamma = _series_like(alpha, 'Gamma', publisher=alpha.publisher,
                         is_comics_publication=False)
    delta = _series_like(alpha, 'Delta', publisher=alpha.publisher,
                         is_comics_publication=True, deleted=True)
    base = _naming(_issue(alpha, 1), names)
    _naming(_issue(alpha, 2), names, both=True)     # counted once each
    _naming(_issue(alpha, 3, variant_of=base), names)   # a variant
    _naming(_issue(alpha, 4, deleted=True), names)      # deleted
    _naming(_issue(gamma, 1), names)            # not a comics publication
    _naming(_issue(delta, 1), names)            # in a deleted series
    for kind in names:
        kind.objects.update(issue_count=99)

    reset_publisher_series_issue_count_cache()

    counts = {kind.__name__: [kind.objects.get(id=record.id).issue_count
                              for record in records]
              for kind, records in names.items()}
    assert counts == {
        'IndiciaPublisher': [2, 0], 'BrandGroup': [2, 0], 'Brand': [2, 1],
        'Printer': [2, 0], 'IndiciaPrinter': [2, 1]}


@pytest.mark.django_db
def test_recount_brand_group_without_its_deleted_emblems(two_series, names):
    """The issues of a deleted emblem do not count for its group."""
    _naming(_issue(two_series[0], 1), names)
    Brand.objects.filter(name='Emblem 1').update(deleted=True)
    BrandGroup.objects.update(issue_count=99)

    reset_publisher_series_issue_count_cache()

    group = BrandGroup.objects.get(name='Group 1')
    assert group.issue_count == 0
