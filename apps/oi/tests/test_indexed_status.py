"""The index status of an issue comes from the pages of its sequences."""

import pytest

from apps.gcd.models import Issue, Story, STORY_TYPES
from apps.gcd.models.issue import INDEXED


@pytest.mark.django_db
@pytest.mark.parametrize(
    'pages, comics, ads, issue_uncertain, story_uncertain, status', [
        (40, 16, None, False, False, 'full'),
        (40, 15, None, False, False, 'ten_percent'),
        (40, 15, 10, False, False, 'full'),
        (40, 14, 10, False, False, 'ten_percent'),
        (40, 4, None, False, False, 'ten_percent'),
        (40, 3, None, False, False, 'partial'),
        (40, 3, 10, False, False, 'ten_percent'),
        (40, 16, None, True, False, 'partial'),
        (40, 16, None, False, True, 'partial'),
        (40, 15, None, True, True, 'ten_percent'),
        (40, None, 10, False, False, 'some_data'),
        (40, 0, 40, False, False, 'partial'),
        (40, None, None, False, False, 'skeleton'),
        (None, 16, None, False, False, 'partial')])
def test_status_by_the_pages(any_added_series, pages, comics, ads,
                             issue_uncertain, story_uncertain, status):
    """Full from 40% of comics, or from 50% of the pages without ads."""
    issue = Issue.objects.create(
      series=any_added_series, number='1', sort_code=0, page_count=pages,
      page_count_uncertain=issue_uncertain)
    for number, (story_type, count) in enumerate(
      (('comic story', comics), ('ad', ads))):
        if count is not None:
            Story.objects.create(
              issue=issue, type_id=STORY_TYPES[story_type],
              sequence_number=number, page_count=count,
              page_count_uncertain=story_uncertain)

    issue.set_indexed_status()

    issue.refresh_from_db()
    assert issue.is_indexed == INDEXED[status]
