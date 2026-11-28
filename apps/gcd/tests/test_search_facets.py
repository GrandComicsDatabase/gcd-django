from datetime import date
from unittest.mock import Mock

import pytest

from apps.select.views import form_filter_facets


def test_filter_form_reuses_facet_counts_for_all_fields_and_years():
    results = Mock()
    results.facet_counts.return_value = {
        'fields': {'language': [('en', 42), ('fr', 3)], 'publisher': [('DC', 12)]},
        'dates': {'date': [(date(1988, 1, 1), 0), (date(1989, 1, 1), 17)]},
    }
    labels = {'en': 'English', 'fr': 'Français'}
    form_class = form_filter_facets(results, ['language', 'publisher'],
                                    {'language': labels.__getitem__}, dates=True)
    results.facet_counts.assert_not_called()

    form = form_class({'language': ['fr'], 'publisher': ['DC'], 'dates': ['1989']})
    results.facet_counts.assert_called_once_with()
    assert form.fields['language'].choices == [('en', 'English (42)'), ('fr', 'Français (3)')]
    assert form.fields['publisher'].choices == [('DC', 'DC (12)')]
    assert form.fields['dates'].choices == [('1989', '1989 (17)')]
    assert form.is_valid()
    assert form.cleaned_data == {'language': ['fr'], 'publisher': ['DC'], 'dates': ['1989']}

    form_class()
    assert results.facet_counts.call_count == 2


@pytest.mark.parametrize(('dates', 'has_date_counts'), [(False, True), (True, False)])
def test_filter_form_without_year_choices(dates, has_date_counts):
    counts = {'fields': {'publisher': [('DC', 12)]}}
    if has_date_counts:
        counts['dates'] = {'date': [(date(1989, 1, 1), 17)]}
    results = Mock()
    results.facet_counts.return_value = counts

    form = form_filter_facets(results, ['publisher'], dates=dates)()

    results.facet_counts.assert_called_once_with()
    assert list(form.fields) == ['publisher']
    assert form.fields['publisher'].choices == [('DC', 'DC (12)')]


def test_filter_form_without_fields_does_not_fetch_counts():
    results = Mock()

    assert not form_filter_facets(results, [])().fields
    results.facet_counts.assert_not_called()
