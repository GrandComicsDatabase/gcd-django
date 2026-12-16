"""The statistics after an approved change of the language of a series.

Sources: the rebuild of the statistics, CountStats.init_stats, counts as
"issue indexes" only issues with no variant_of; #1179: the record "holds
only its series, number and place", and the rest, the index status too,
"is read from the indexed issue", which counts its index once. The
counts that an approved change updates must agree with a rebuild.
"""

import pytest

from apps.gcd.models import Issue, Series, INDEXED
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, SeriesRevision
from apps.stats.models import CountStats
from apps.stddata.models import Language

VARIANT = 1
ALSO_KNOWN_AS = 2


def _issue_indexes(language):
    """Return the stored "issue indexes" count of `language`."""
    return CountStats.objects.get(name='issue indexes', language=language,
                                  country=None).count


@pytest.mark.django_db
@pytest.mark.parametrize('relation_type', (ALSO_KNOWN_AS, VARIANT))
def test_language_change_keeps_the_issue_indexes(any_added_series,
                                                 any_indexer,
                                                 relation_type):
    """A series that holds only the record (or a variant) of an indexed
    issue of another series changes its language: no language gains or
    loses an issue index.

    First Series #1 is indexed; The Test Series holds #34, its record or
    its variant, which copies its index status. The rebuild counts the
    index once, for the language of First Series. The approved change
    moves The Test Series to Other Test Language; the stored counts of
    both languages stay as the rebuild gives them.
    """
    second = any_added_series
    first = Series.objects.create(
        name='First Series', sort_name='First Series', year_began=1990,
        publisher=second.publisher, country=second.country,
        language=second.language, is_comics_publication=True,
        has_gallery=False)
    base = Issue.objects.create(series=first, number='1', sort_code=1,
                                is_indexed=INDEXED['full'])
    Issue.objects.create(series=second, number='34', sort_code=1,
                         variant_of=base, relation_type=relation_type,
                         is_indexed=INDEXED['full'])
    old_language = second.language
    new_language = Language.objects.get_or_create(
        code='XZY', defaults={'name': 'Other Test Language'})[0]
    for language in (old_language, new_language):
        CountStats.objects.init_stats(language=language)
    assert (_issue_indexes(old_language),
            _issue_indexes(new_language)) == (1, 0)

    changeset = Changeset.objects.create(
        indexer=any_indexer, state=states.OPEN, change_type=CTYPES['series'])
    revision = SeriesRevision.clone(data_object=second, changeset=changeset)
    revision.language = new_language
    revision.save()
    revision.commit_to_display()

    assert (_issue_indexes(old_language),
            _issue_indexes(new_language)) == (1, 0)
