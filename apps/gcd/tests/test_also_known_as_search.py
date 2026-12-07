"""Advanced search tells an "also known as" record from a variant.

Source: the decision "R-L mycomics, API v2, search" of round 2 on #1179
(gcd-pr-testi/cover-indicia/pr-aka/decisione-giro2.md): is_variant True
finds variants only; False finds base issues and records; has_variants
counts variants only. #1179: "These records are not variant issues";
the plan accepts the issue listed twice, once per name.
"""

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import RequestFactory

from apps.gcd.models import Issue, Publisher, Series
from apps.gcd.views.search import do_advanced_search
from apps.stddata.models import Country, Language

VARIANT = 1
ALSO_KNOWN_AS = 2


def _search(**fields):
    """Return the ids of the issues of Search Publisher found."""
    request = RequestFactory().get(
        '/search/advanced/process/',
        dict({'target': 'issue', 'method': 'icontains',
              'pub_name': 'Search Publisher'}, **fields))
    request.user = AnonymousUser()
    items, _target = do_advanced_search(request)
    return set(items.values_list('id', flat=True))


@pytest.fixture
def issues(db):
    """A base with a variant and a record; a base with only a record."""
    country = Country.objects.get_or_create(
        code='zq', defaults={'name': 'Testland Search'})[0]
    language = Language.objects.get_or_create(
        code='zq', defaults={'name': 'Testish Search'})[0]
    publisher = Publisher.objects.create(name='Search Publisher',
                                         country=country, year_began=1990)
    first, second = [Series.objects.create(
        name=name, sort_name=name, year_began=1990, country=country,
        language=language, publisher=publisher, is_comics_publication=True,
        has_gallery=False) for name in ('Test Series', 'Second Series')]
    base = Issue.objects.create(series=first, number='1', sort_code=1)
    variant = Issue.objects.create(series=first, number='1', sort_code=2,
                                   variant_of=base, variant_name='Cover B',
                                   relation_type=VARIANT)
    record = Issue.objects.create(series=second, number='34', sort_code=1,
                                  variant_of=base,
                                  relation_type=ALSO_KNOWN_AS)
    lone = Issue.objects.create(series=first, number='2', sort_code=3)
    lone_record = Issue.objects.create(series=second, number='35',
                                       sort_code=2, variant_of=lone,
                                       relation_type=ALSO_KNOWN_AS)
    return {'base': base, 'variant': variant, 'record': record,
            'lone': lone, 'lone_record': lone_record}


@pytest.mark.parametrize('fields, expected', [
    ({'is_variant': 'True'}, {'variant'}),
    ({'is_variant': 'False'}, {'base', 'record', 'lone', 'lone_record'}),
    ({'has_variants': 'True'}, {'base'}),
    ({'has_variants': 'False'},
     {'variant', 'record', 'lone', 'lone_record'}),
])
def test_variant_fields_leave_records_out(issues, fields, expected):
    """Is a Variant and Has Variants count variants, not records."""
    assert _search(**fields) == {issues[name].id for name in expected}
