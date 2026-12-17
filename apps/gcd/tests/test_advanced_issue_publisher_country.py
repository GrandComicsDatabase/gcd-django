"""Advanced Issue pages fetch only the publisher countries they display."""

import re

import pytest
from django.db import connection

from apps.gcd.models import Issue, Publisher, Series
from apps.stddata.models import Country, Language


PROCESS = '/search/advanced/process/'
PREFIX = 'Publisher Country Batch Fixture'


@pytest.fixture
def publisher_country_pages(db):
    language, _ = Language.objects.get_or_create(
        code='zpc', defaults={'name': 'Country fixture language'})
    series_country, _ = Country.objects.get_or_create(
        code='qv', defaults={'name': 'Series-only country'})
    countries = []
    issues = []
    for code, size in (('qx', 50), ('qy', 50), ('qz', 2)):
        country, _ = Country.objects.get_or_create(
            code=code, defaults={'name': f'Publisher country {code}'})
        countries.append(country)
        publisher = Publisher.objects.create(
            name=f'Fixture Publisher {code}', country=country, year_began=1991)
        name = f'{PREFIX} {code}'
        series = Series.objects.create(
            name=name, sort_name=name, year_began=1991, publisher=publisher,
            country=series_country, language=language)
        Issue.objects.bulk_create([
            Issue(series=series, number=str(i), sort_code=i)
            for i in range(1, size + 1)
        ])
        issues.extend(Issue.objects.filter(series=series).order_by('sort_code'))
    return countries, series_country, issues


@pytest.mark.parametrize('page', [1, 2])
def test_batches_only_visible_publisher_countries(client, publisher_country_pages,
                                                 page):
    countries, series_country, issues = publisher_country_pages
    visible_countries = countries[:2] if page == 1 else countries[2:]
    visible_issues = issues[:100] if page == 1 else issues[100:]
    lookups = []

    def record_countries(execute, sql, params, many, context):
        # Ignore the search form's country picker, which is not a row lookup.
        sql_shape = sql.replace('`', '').replace('"', '')
        if re.search(r'\bFROM stddata_country\s+WHERE\s+\(*stddata_country\.id'
                     r'\)*\s+(?:=|IN\b)', sql_shape, re.I):
            lookups.append(tuple(params or ()))
        return execute(sql, params, many, context)

    with connection.execute_wrapper(record_countries):
        response = client.get(PROCESS, {
            'target': 'issue', 'series': PREFIX, 'method': 'istartswith',
            'order1': 'series', 'page': page,
        })

    assert response.status_code == 200
    assert response.context['page'].paginator.count == 102
    assert [row.record.pk for row in response.context['table'].paginated_rows] == [
        issue.pk for issue in visible_issues
    ]
    html = response.content.decode()
    for country in countries + [series_country]:
        flag = f'/flags/{country.code}.png'
        assert (flag in html) == (country in visible_countries)
    assert len(lookups) == 1
    assert set(lookups[0]) == {country.pk for country in visible_countries}
