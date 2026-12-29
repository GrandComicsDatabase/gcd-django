"""The checks of the dates in the edit form of one issue."""
import pytest

from apps.oi.forms.issue import get_issue_revision_form
from apps.oi.models import IssueRevision
from apps.oi.tests.test_trailing_semicolons import _post_data

NO_KEY_DATE = 'Dates are present, but the key date is empty.'


@pytest.fixture
def form_with_dates(any_added_issue, any_editing_changeset, any_indexer):
    """Return a function that posts the form of an issue with some dates."""
    revision = IssueRevision.clone(data_object=any_added_issue,
                                   changeset=any_editing_changeset)
    form_class = get_issue_revision_form(
      publisher=any_added_issue.series.publisher, revision=revision,
      user=any_indexer)

    def post(**dates):
        """Post the page as rendered, with only these dates filled."""
        data = _post_data(form_class(instance=revision))
        for name in ('publication_date', 'key_date', 'on_sale_date',
                     'year_on_sale', 'month_on_sale', 'day_on_sale'):
            data[name] = dates.get(name, '')
        return form_class(data, instance=revision)

    return post


@pytest.mark.django_db
def test_key_date_with_dots_gets_dashes(form_with_dates):
    """A key date typed with dots is saved with dashes."""
    form = form_with_dates(key_date='1990.01.00')

    assert form.is_valid(), form.errors
    assert form.cleaned_data['key_date'] == '1990-01-00'


@pytest.mark.django_db
@pytest.mark.parametrize('day', ['1799-12-31', '2100-01-01'])
def test_on_sale_date_of_an_unreasonable_year_is_refused(form_with_dates,
                                                         day):
    """The on-sale date is refused before 1800 and after 2099."""
    form = form_with_dates(key_date='1990-01-00', on_sale_date=day)

    assert not form.is_valid()
    assert form.non_field_errors() == ['Unreasonable year entered.']


@pytest.mark.django_db
@pytest.mark.parametrize('day, parts', [
    ('1800-01-01', (1800, 1, 1)),
    ('2099-12-31', (2099, 12, 31))])
def test_on_sale_date_of_the_first_and_last_year(form_with_dates, day, parts):
    """The first and the last year are accepted; the date fills the three
    separate fields."""
    form = form_with_dates(key_date='1990-01-00', on_sale_date=day)

    assert form.is_valid(), form.errors
    assert tuple(form.cleaned_data[name] for name in (
      'year_on_sale', 'month_on_sale', 'day_on_sale')) == parts


@pytest.mark.django_db
@pytest.mark.parametrize('dates', [
    {'publication_date': 'January 1990'},
    {'year_on_sale': '1990'}])
def test_dates_without_a_key_date_are_refused(form_with_dates, dates):
    """A publication date or an on-sale year alone needs a key date."""
    form = form_with_dates(**dates)

    assert not form.is_valid()
    assert form.non_field_errors() == [NO_KEY_DATE]


@pytest.mark.django_db
def test_issue_without_any_date_is_accepted(form_with_dates):
    """The key date may be empty when there is no other date."""
    form = form_with_dates()

    assert form.is_valid(), form.errors
    assert form.cleaned_data['key_date'] == ''
