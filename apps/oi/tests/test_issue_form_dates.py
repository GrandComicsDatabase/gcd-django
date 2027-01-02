"""The checks of the dates in the edit form of one issue."""
from html import unescape

import pytest

from crispy_forms.utils import render_crispy_form

from apps.oi.forms.issue import get_issue_revision_form
from apps.oi.forms.support import GENERIC_ERROR_MESSAGE
from apps.oi.models import IssueRevision
from apps.oi.tests.test_trailing_semicolons import _post_data

KEY_DATE_EMPTY = (
  'The key date is empty: the page writes it only from a publication date '
  'that it can read. Enter the key date as YYYY-MM-DD, with 00 for an '
  'unknown month or day.')
KEY_DATE_FOR_ON_SALE = (
  'The key date is empty, but there is an on-sale date. Enter the key date '
  'as YYYY-MM-DD, with 00 for an unknown month or day.')
KEY_DATE_WRONG = (
  'The key date "%s" is not valid: the day must exist, in a year from 1700 '
  'to 2099. Enter it as YYYY-MM-DD, with 00 for an unknown month or day.')
ON_SALE_WRONG = (
  'The on-sale date "%s" is not valid: the day must exist, in a year from '
  '1800 to 2099.')
ON_SALE_FORM = ' Enter it as YYYY-MM-DD.'
ON_SALE_YEAR_WRONG = (
  'The on-sale year "%s" is not valid. Enter a year from 1800 to 2099, or '
  'its first three digits for a decade.')


def _row_of(form, name):
    """Return the row of a field as the page shows it."""
    page = unescape(render_crispy_form(form))
    field = page.index('name="%s"' % name)
    return page[page.rindex('<tr', 0, field):page.index('</tr>', field)]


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
    assert form.errors == {
      'on_sale_date': [ON_SALE_WRONG % day + ON_SALE_FORM],
      '__all__': [GENERIC_ERROR_MESSAGE]}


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
@pytest.mark.parametrize('dates, error', [
    ({'publication_date': 'January 1990'}, KEY_DATE_EMPTY),
    ({'year_on_sale': '1990'}, KEY_DATE_FOR_ON_SALE),
    ({'on_sale_date': '1990-01-15'}, KEY_DATE_FOR_ON_SALE),
    ({'publication_date': 'Winter 1990', 'on_sale_date': '1990-01-15'},
     KEY_DATE_EMPTY)])
def test_dates_without_a_key_date_are_refused(form_with_dates, dates, error):
    """A publication date or an on-sale date alone needs a key date: the
    box of the key date says what to enter. What was typed stays."""
    form = form_with_dates(**dates)

    assert not form.is_valid()
    assert form.errors == {'key_date': [error],
                           '__all__': [GENERIC_ERROR_MESSAGE]}
    assert error in _row_of(form, 'key_date')
    for name, typed in dates.items():
        assert 'value="%s"' % typed in _row_of(form, name)
        assert error not in _row_of(form, name)


@pytest.mark.django_db
@pytest.mark.parametrize('typed', [
    '1990-5-1', 'May 1990', '1990-14-00', '1990-19-00', '1990-02-31',
    '1990.02.31', '1959-02-29', '1990-00-32', '1990-13-32', '1699-01-00',
    '2100-01-00'])
def test_wrong_key_date_is_named_with_its_form(form_with_dates, typed):
    """A key date in another form, or of a day that does not exist, is
    named at its box, which keeps it."""
    form = form_with_dates(publication_date='1990', key_date=typed)

    assert form.errors == {'key_date': [KEY_DATE_WRONG % typed],
                           '__all__': [GENERIC_ERROR_MESSAGE]}
    row = _row_of(form, 'key_date')
    assert KEY_DATE_WRONG % typed in row
    assert 'value="%s"' % typed in row


@pytest.mark.django_db
@pytest.mark.parametrize('typed', [
    '1990-00-00', '1990-02-00', '1990-02-28', '1992-02-29', '1990-12-31',
    '1990-13-00', '1990-13-31', '1990-00-31', '1700-01-00', '2099-12-31'])
def test_valid_key_date_shows_no_error(form_with_dates, typed):
    """The special months 00 and 13 of the wiki are valid too."""
    form = form_with_dates(publication_date='1990', key_date=typed)

    assert form.is_valid(), form.errors
    assert form.cleaned_data['key_date'] == typed


@pytest.mark.django_db
@pytest.mark.parametrize('dates, field, error', [
    ({'on_sale_date': '1990-02-31'}, 'on_sale_date',
     ON_SALE_WRONG % '1990-02-31' + ON_SALE_FORM),
    ({'on_sale_date': '31.1.1990'}, 'on_sale_date',
     ON_SALE_WRONG % '31.1.1990' + ON_SALE_FORM),
    ({'on_sale_date': '1990-02'}, 'on_sale_date',
     ON_SALE_WRONG % '1990-02' + ON_SALE_FORM),
    ({'year_on_sale': '2001', 'month_on_sale': '4', 'day_on_sale': '31'},
     'day_on_sale', ON_SALE_WRONG % '2001-04-31'),
    ({'year_on_sale': '1799'}, 'year_on_sale', ON_SALE_YEAR_WRONG % 1799),
    ({'year_on_sale': '2100'}, 'year_on_sale', ON_SALE_YEAR_WRONG % 2100)])
def test_wrong_on_sale_date_is_named_with_its_form(form_with_dates, dates,
                                                   field, error):
    """A wrong on-sale date is named at its box; the boxes keep it."""
    form = form_with_dates(key_date='1990-01-00', **dates)

    assert form.errors == {field: [error],
                           '__all__': [GENERIC_ERROR_MESSAGE]}
    assert error in _row_of(form, field)
    for name, typed in dates.items():
        assert 'value="%s"' % typed in _row_of(form, name)


@pytest.mark.django_db
@pytest.mark.parametrize('parts', [
    ('2001', '4', '30'), ('1992', '2', '29'), ('2001', '4', ''),
    ('2001', '', '31'), ('2001', '', ''), ('199', '', ''),
    ('199', '2', '31'), ('', '2', '31')])
def test_on_sale_boxes_that_can_be_a_date_show_no_error(form_with_dates,
                                                        parts):
    """A day is checked only with its month and its whole year."""
    form = form_with_dates(key_date='1990-01-00', **dict(zip(
      ('year_on_sale', 'month_on_sale', 'day_on_sale'), parts)))

    assert form.is_valid(), form.errors


@pytest.fixture
def edit_wrong_dates(any_added_issue, any_editing_changeset, any_indexer):
    """Return a function that changes boxes of an issue whose saved dates
    are 1997-02-29, a day that does not exist, and posts its form."""
    revision = IssueRevision.clone(data_object=any_added_issue,
                                   changeset=any_editing_changeset)
    revision.publication_date = '29 febbraio 1997'
    revision.key_date = '1997-02-29'
    (revision.year_on_sale, revision.month_on_sale,
     revision.day_on_sale) = 1997, 2, 29
    revision.save()
    form_class = get_issue_revision_form(
      publisher=any_added_issue.series.publisher, revision=revision,
      user=any_indexer)

    def post(saved_day=29, **changed):
        """Post the page as rendered, with these boxes changed. The saved
        on-sale date may have another day."""
        revision.day_on_sale = saved_day
        data = _post_data(form_class(instance=revision))
        data.update(changed)
        return form_class(data, instance=revision)

    return post


@pytest.mark.django_db
@pytest.mark.parametrize('changed, dates', [
    ({}, ('1997-02-29', 1997, 2, 29)),
    ({'key_date': '1997-02-28'}, ('1997-02-28', 1997, 2, 29)),
    ({'day_on_sale': '28'}, ('1997-02-29', 1997, 2, 28)),
    ({'day_on_sale': ''}, ('1997-02-29', 1997, 2, None)),
    ({'month_on_sale': '3'}, ('1997-02-29', 1997, 3, 29)),
    ({'year_on_sale': '1996'}, ('1997-02-29', 1996, 2, 29))])
def test_saved_day_that_does_not_exist_does_not_stop_an_edit(
        edit_wrong_dates, changed, dates):
    """Another edit, or the correction of one date, is saved."""
    form = edit_wrong_dates(page_count='48', **changed)

    assert form.is_valid(), form.errors
    saved = form.save(commit=False)
    assert saved.page_count == 48
    assert (saved.key_date, saved.year_on_sale, saved.month_on_sale,
            saved.day_on_sale) == dates


@pytest.mark.django_db
@pytest.mark.parametrize('changed, field, error', [
    ({'key_date': '1997-02-30'}, 'key_date', KEY_DATE_WRONG % '1997-02-30'),
    ({'day_on_sale': '30'}, 'day_on_sale', ON_SALE_WRONG % '1997-02-30'),
    ({'month_on_sale': '4', 'day_on_sale': '31'}, 'day_on_sale',
     ON_SALE_WRONG % '1997-04-31'),
    ({'saved_day': 31, 'month_on_sale': '4'}, 'day_on_sale',
     ON_SALE_WRONG % '1997-04-31'),
    ({'year_on_sale': '1998'}, 'day_on_sale', ON_SALE_WRONG % '1998-02-29')])
def test_another_day_that_does_not_exist_is_refused(edit_wrong_dates, changed,
                                                    field, error):
    """A wrong date typed now is refused; the saved one has no error."""
    form = edit_wrong_dates(page_count='48', **changed)

    assert form.errors == {field: [error],
                           '__all__': [GENERIC_ERROR_MESSAGE]}


@pytest.mark.django_db
def test_saved_wrong_days_have_no_error_beside_another_one(edit_wrong_dates):
    """A page that comes back for another error does not ask for them."""
    form = edit_wrong_dates(page_count='abc')

    assert set(form.errors) == {'page_count', '__all__'}


@pytest.mark.django_db
def test_issue_without_any_date_is_accepted(form_with_dates):
    """The key date may be empty when there is no other date."""
    form = form_with_dates()

    assert form.is_valid(), form.errors
    assert form.cleaned_data['key_date'] == ''


@pytest.mark.django_db
def test_page_with_errors_has_the_saved_key_date(form_with_dates,
                                                 any_added_issue):
    """After an error the box has the posted key date, and the page still
    knows the saved one, to go back to it."""
    form = form_with_dates(key_date='1991-02-00', on_sale_date='1799-12-31')

    assert not form.is_valid()
    box = str(form['key_date'])
    assert any_added_issue.publication_date
    assert 'data-saved="%s"' % any_added_issue.publication_date in str(
      form['publication_date'])
    assert any_added_issue.key_date not in ('', '1991-02-00')
    assert 'data-saved="%s"' % any_added_issue.key_date in box
    assert 'value="1991-02-00"' in box


@pytest.mark.django_db
def test_new_issue_has_no_saved_key_date(any_added_issue, any_indexer):
    """A new issue has no key date to go back to."""
    series = any_added_issue.series
    form = get_issue_revision_form(
      publisher=series.publisher, series=series, user=any_indexer)()

    assert 'data-saved=""' in str(form['key_date'])
    assert 'data-saved=""' in str(form['publication_date'])
