from django.db.models import Q, F, Count, Case, When

from apps.stats.models import CountStats
from apps.gcd.models import (
    Brand, BrandGroup, IndiciaPublisher, Issue, Publisher, Series)
from apps.gcd.models.publisher import IndiciaPrinter, Printer
from apps.stddata.models import Language, Country


def main():
    CountStats.objects.all().delete()
    CountStats.objects.init_stats()

    for i in Language.objects.all():
        if Series.objects.filter(language=i).exists():
            CountStats.objects.init_stats(language=i)

    for i in Country.objects.all():
        if Series.objects.filter(country=i).exists():
            CountStats.objects.init_stats(country=i)

def reset_series_issue_count_cache():
    # -------------------------------------------------------------------------
    # Rebuild Series.issue_count Caches
    # -------------------------------------------------------------------------
    # An issue contributes +1 to a Series count if:
    #   (a) It is a standard base issue (variant_of is NULL)
    #   (b) It is a cross-series variant (its series differs from its base issue's series)
    # Standard variants within the same series do not count, preventing inflation.
    #
    # This bulk aggregation MUST remain synchronized with the real-time Python
    # logic in `apps.gcd.models.issue.Issue.stat_counts()`.

    from django.db.models import Subquery, OuterRef
    from django.db.models.functions import Coalesce

    subquery = Issue.objects.filter(
        deleted=False,
        series_id=OuterRef('pk')
    ).filter(
        Q(variant_of__isnull=True) | ~Q(series_id=F('variant_of__series_id'))
    ).values('series_id').annotate(c=Count('id')).values('c').order_by()

    Series.objects.update(issue_count=Coalesce(Subquery(subquery), 0))


def reset_publisher_series_issue_count_cache():
    """
    Recount the counts of publishers, and the issue_count of indicia
    publishers, brand groups, brand emblems, printers and indicia printers.

    Approvals change these counts by steps: update_cached_counts() adds
    the deltas of Series.stat_counts() and Issue.stat_counts().
    This recount gives the totals of those steps:

    - series_count: the series that are not deleted, comics
      publications or not ('series' and 'publisher series');
    - indicia_publisher_count: the indicia publishers that are not
      deleted;
    - issue_count: the issues that are not deleted and not variants,
      in series that are not deleted and are comics publications.  An
      issue counts once for a brand group or a printer, also when it has
      two emblems of the group or two indicia printers of the printer.

    Unlike Series.issue_count, a variant whose base issue is in another
    series is not counted.
    """
    from django.db.models import Subquery, OuterRef
    from django.db.models.functions import Coalesce

    series = Series.objects.filter(
        deleted=False, publisher_id=OuterRef('pk'),
    ).values('publisher_id').annotate(
        c=Count('id')).values('c').order_by()

    indicia_publishers = IndiciaPublisher.objects.filter(
        deleted=False, parent_id=OuterRef('pk'),
    ).values('parent_id').annotate(
        c=Count('id')).values('c').order_by()

    def issues(path, **kwargs):
        """Count the issues that lead by path to the updated record."""
        return Coalesce(Subquery(Issue.objects.filter(
            deleted=False, variant_of__isnull=True, series__deleted=False,
            series__is_comics_publication=True,
            **{path: OuterRef('pk')}, **kwargs,
        ).values(path).annotate(
            c=Count('id', distinct=True)).values('c').order_by()), 0)

    Publisher.objects.update(
        series_count=Coalesce(Subquery(series), 0),
        indicia_publisher_count=Coalesce(Subquery(indicia_publishers), 0),
        issue_count=issues('series__publisher'))
    IndiciaPublisher.objects.update(issue_count=issues('indicia_publisher'))
    BrandGroup.objects.update(issue_count=issues(
        'brand_emblem__group', brand_emblem__deleted=False))
    Brand.objects.update(issue_count=issues('brand_emblem'))
    Printer.objects.update(issue_count=issues('indicia_printer__parent'))
    IndiciaPrinter.objects.update(issue_count=issues('indicia_printer'))


def run():
    main()
    # only reset the series issue count cache if explicitly requested
    # reset_series_issue_count_cache()
    # only recount the publishers, brands and printers if explicitly
    # requested
    # reset_publisher_series_issue_count_cache()
