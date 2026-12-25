"""Global statistics count an "also known as" record as no variant.

Source: #1179: "not counted among the variant issues", while in the
second series the record sits at its place in the "issue count".
init_stats counts as variant issues only relation_type 1, so a
reset_stats run agrees with the incremental counts; the series issue
count rebuild still counts the record in its series.
"""

import pytest

from apps.gcd.models import Issue, Publisher, Series
from apps.stats.models import CountStats
from apps.stddata.models import Country, Language
from scripts.reset_stats import reset_series_issue_count_cache

ALSO_KNOWN_AS = 2


@pytest.fixture
def two_series(db):
    """Alpha holds a base issue; Beta holds a variant of it from
    another series and the record of it."""
    country, _ = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Stats'})
    language, _ = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Stats'})
    publisher = Publisher.objects.create(
        name='Test Publisher', country=country, year_began=1990)

    def series(name):
        """Make a comics series with this name in the test country."""
        return Series.objects.create(
            name=name, sort_name=name, year_began=1990, country=country,
            language=language, publisher=publisher,
            is_comics_publication=True, has_gallery=False)

    alpha, beta = series('Alpha'), series('Beta')
    base = Issue.objects.create(series=alpha, number='1', sort_code=1)
    Issue.objects.create(series=beta, number='1', sort_code=1,
                         variant_of=base, variant_name='Cover B')
    Issue.objects.create(series=beta, number='34', sort_code=2,
                         variant_of=base, relation_type=ALSO_KNOWN_AS)
    return country, language, alpha, beta


def _stat(name, **where):
    """Return the count of the CountStats row with this name."""
    return CountStats.objects.get(name=name, **where).count


@pytest.mark.parametrize('scope', ('country', 'language'))
def test_init_stats_counts_the_record_as_no_variant(two_series, scope):
    """The record is neither a variant issue nor a second issue."""
    country, language, _, _ = two_series
    where = {'country': country if scope == 'country' else None,
             'language': language if scope == 'language' else None}

    CountStats.objects.init_stats(**{scope: where[scope]})

    assert _stat('variant issues', **where) == 1
    assert _stat('issues', **where) == 1


def test_series_issue_count_keeps_the_record(two_series):
    """Rebuilding the cached issue counts counts the record in Beta,
    like the variant whose base is in Alpha. A guard: the rebuild
    already does so."""
    _, _, alpha, beta = two_series
    Series.objects.update(issue_count=99)

    reset_series_issue_count_cache()

    alpha.refresh_from_db()
    beta.refresh_from_db()
    assert (alpha.issue_count, beta.issue_count) == (1, 2)
