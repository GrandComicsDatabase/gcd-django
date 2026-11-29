"""A list asked for a page past its end shows the rows of its last page."""

import pytest
from django.contrib.auth.models import User
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.mycomics.models import Collector, ConditionGradeScale, \
                                 ReadingOrder, ReadingOrderItem
from apps.stddata.models import Country, Language


@pytest.fixture
def issues(db):
    """102 issues of one series, in the order of their sort codes."""
    country = Country.objects.get_or_create(
      code='xp', defaults={'name': 'Some Country'})[0]
    language = Language.objects.get_or_create(
      code='zzp', defaults={'name': 'Some Language'})[0]
    publisher = Publisher.objects.create(
      name='Some Publisher', country=country, year_began=1990)
    series = Series.objects.create(
      name='Some Series', sort_name='Some Series', year_began=1990,
      country=country, language=language, publisher=publisher)
    Issue.objects.bulk_create([
      Issue(series=series, number=str(code), sort_code=code)
      for code in range(1, 103)])
    return list(Issue.objects.filter(series=series).order_by('sort_code'))


def shown(response):
    """The page number of the list header and the records of its table."""
    assert response.status_code == 200
    return (response.context['page'].number,
            [row.record for row in
             response.context['table'].paginated_rows])


def test_publisher_issues_page_past_the_end(client, issues):
    """100 issues a page: page 99 of 102 issues shows the last two."""
    url = '/publisher/%d/issues/' % issues[0].series.publisher_id

    assert shown(client.get(url, {'page': 99})) == (2, issues[-2:])


def test_publisher_issues_per_page_past_the_end(client, issues):
    """A per_page of 200 in the address: the 102 issues are one page."""
    url = '/publisher/%d/issues/' % issues[0].series.publisher_id

    assert shown(client.get(url, {'page': 2, 'per_page': 200})) == \
        (2, issues)


@pytest.mark.parametrize('per_page', ['0', '-5'])
def test_publisher_issues_per_page_under_one(client, issues, per_page):
    """A per_page under 1 in the address keeps 100 issues a page."""
    url = '/publisher/%d/issues/' % issues[0].series.publisher_id

    assert shown(client.get(url, {'page': 99, 'per_page': per_page})) == \
        (2, issues[-2:])


def test_reading_list_page_past_the_end(client, issues):
    """25 issues a page: page 99 of a list of 26 issues shows the last."""
    user = User.objects.create_user('some.reader')
    Collector.objects.create_collector(
      user, grade_system=ConditionGradeScale.objects.create(name='Scale'),
      default_language=issues[0].series.language)
    reading_list = ReadingOrder.objects.create(
      collector=user.collector, name='Some List', public=True)
    items = [ReadingOrderItem.objects.create(
               reading_order=reading_list, issue=issue, sequence_number=n)
             for n, issue in enumerate(issues[:26])]
    url = reverse('view_reading_order',
                  kwargs={'reading_order_id': reading_list.id})

    assert shown(client.get(url, {'page': 99})) == (2, items[-1:])
