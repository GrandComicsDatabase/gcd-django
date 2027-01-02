"""
Submit of a series change whose years are outside the years of its
publisher: the indexer confirms the submission on a page first (issue
#1289). The indexer can still submit, since the publisher years may be
wrong.
"""
import re
from html.parser import HTMLParser

import pytest

from django.contrib.auth.models import Permission
from django.urls import reverse

from apps.gcd.models import Publisher, Series
from apps.gcd.models.datasource import ExternalSite
from apps.oi import states
from apps.oi.models import Changeset, CTYPES, IssueRevision, \
                           PublisherRevision, SeriesRevision
from apps.oi.tests.test_add_official_name import rendered_form

COMMENT = 'Checked on the cover'
QUESTION = 'Are you sure you want to submit the change for'


class _ConfirmForms(HTMLParser):
    """Collects each POST form of a page: its action, the values of its
    hidden inputs, the names and values of its submit controls, and the
    name of every control that the Tab key reaches."""

    def __init__(self):
        """Starts with no forms."""
        super().__init__()
        self.forms = []

    def handle_starttag(self, tag, attrs):
        """Keeps the action and the inputs of each POST form."""
        attrs = dict(attrs)
        if tag == 'form' and attrs.get('method', '').upper() == 'POST':
            self.forms.append({'action': attrs.get('action'), 'hidden': {},
                               'submit': {}, 'tab_stops': []})
            return
        if tag not in ('input', 'button') or not self.forms:
            return
        kind = attrs.get('type', 'submit' if tag == 'button' else 'text')
        if kind != 'hidden':
            self.forms[-1]['tab_stops'].append(attrs.get('name'))
        if 'name' in attrs:
            if kind == 'hidden':
                self.forms[-1]['hidden'][attrs['name']] = \
                  attrs.get('value') or ''
            elif kind == 'submit':
                self.forms[-1]['submit'][attrs['name']] = \
                  attrs.get('value') or ''


def _confirm_form(content):
    """The form of the confirmation page, with its Confirm button."""
    parser = _ConfirmForms()
    parser.feed(content)
    forms = [form for form in parser.forms if 'confirm' in form['submit']]
    assert len(forms) == 1
    return forms[0]


@pytest.fixture
def indexer(any_indexer):
    """An indexer who may reserve and submit changes."""
    any_indexer.user_permissions.add(
      Permission.objects.get(codename='can_reserve'))
    return any_indexer


@pytest.fixture
def series(any_added_series):
    """A series from 1990 (current) under a publisher from 1970 to 2000."""
    publisher = any_added_series.publisher
    publisher.year_began = 1970
    publisher.year_began_uncertain = False
    publisher.year_ended = 2000
    publisher.year_ended_uncertain = False
    publisher.save()
    return any_added_series


def _open_change(series, indexer, **values):
    """An open edit of the series with the values set in the revision."""
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['series'])
    revision = SeriesRevision.clone(data_object=series, changeset=changeset)
    for field, value in values.items():
        setattr(revision, field, value)
    revision.save()
    return changeset


def _submit(client, indexer, changeset, **extra):
    """Posts the submit of the changeset with a comment. Opens the page
    of the question when the answer leads to it."""
    client.force_login(indexer)
    url = reverse('submit', kwargs={'id': changeset.id})
    response = client.post(url, {'comments': COMMENT, **extra})
    if response.headers.get('Location') == url:
        return client.get(url)
    return response


def _assert_asks(response, changeset):
    """The confirmation page is shown and nothing is submitted."""
    assert response.status_code == 200
    assert QUESTION in response.content.decode()
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN


def _assert_submitted(response, changeset):
    """The change is submitted at once, without a question."""
    assert response.status_code == 302
    assert response.url == reverse('editing')
    changeset.refresh_from_db()
    assert changeset.state == states.PENDING


@pytest.mark.django_db
def test_submit_asks_when_year_began_before_publisher(client, indexer,
                                                      series):
    '''A Year Began before the publisher's first year needs a confirm.'''
    changeset = _open_change(series, indexer, year_began=1965)

    response = _submit(client, indexer, changeset)

    _assert_asks(response, changeset)
    content = response.content.decode()
    assert 'Year Began 1965 is before the first year 1970 of the ' \
        'publisher' in content
    assert _confirm_form(content)['hidden']['comments'] == COMMENT


@pytest.mark.django_db
def test_confirm_submits_with_the_comment(client, indexer, series):
    '''Confirm on the page submits the change with the typed comment.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset).content.decode()
    form = _confirm_form(page)

    response = client.post(form['action'],
                           {**form['hidden'],
                            'confirm': form['submit']['confirm']})

    _assert_submitted(response, changeset)
    assert changeset.comments.latest('id').text == COMMENT


@pytest.mark.django_db
def test_cancel_goes_back_to_the_change(client, indexer, series):
    '''Cancel on the page submits nothing and opens the change again.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset).content.decode()
    form = _confirm_form(page)

    response = client.post(form['action'],
                           {**form['hidden'],
                            'cancel': form['submit']['cancel']})

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN


@pytest.mark.django_db
def test_cancel_keeps_the_typed_comment(client, indexer, series):
    '''The comment typed before the question is on the edit page that
    Cancel opens, once, as after Save.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset).content.decode()
    form = _confirm_form(page)

    response = client.post(form['action'],
                           {**form['hidden'],
                            'cancel': form['submit']['cancel']},
                           follow=True)

    assert response.content.decode().count(COMMENT) == 1
    comment = changeset.comments.get()
    assert comment.text == COMMENT
    assert comment.commenter == indexer
    assert (comment.old_state, comment.new_state) == (states.OPEN,
                                                      states.OPEN)


@pytest.mark.django_db
def test_cancel_without_a_comment_adds_none(client, indexer, series):
    '''Cancel after a submit with only blanks as comment opens the
    change again and adds no comment to it.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset,
                   comments='  ').content.decode()
    form = _confirm_form(page)

    response = client.post(form['action'],
                           {**form['hidden'],
                            'cancel': form['submit']['cancel']})

    assert response.status_code == 302
    assert response.url == reverse('edit', kwargs={'id': changeset.id})
    assert not changeset.comments.exists()


@pytest.mark.django_db
def test_question_is_in_the_language_of_the_page(client, indexer, series,
                                                 italian):
    '''The title, the question, the reason and both buttons are marked for
    translation, each as one phrase.'''
    changeset = _open_change(series, indexer, year_began=1965,
                             year_ended=2005)
    url = _submit(client, indexer,
                  changeset).wsgi_request.get_full_path()

    page = client.get(url + '?lang=it').content.decode()

    texts = [' '.join(text.split()) for text in re.findall(
      '<title>(.*?)</title>.*?<h2>(.*?)</h2>.*?'
      '<p class="comparison_highlight">(.*?)</p>.*?'
      'name="confirm">(.*?)</button>.*?name="cancel">(.*?)</button>',
      page, re.DOTALL)[0]]
    publisher = series.publisher
    assert texts == [
      'GCD :: [it] Confirm Submission',
      '[it] %s %s?' % (QUESTION, changeset),
      '[it] The years of the series are outside the years of the publisher '
      '%s: [it] Year Began 1965 is before the first year 1970 of the '
      'publisher; [it] Year Ended 2005 is after the last year 2000 of the '
      'publisher. The years of the publisher may be wrong: you can still '
      'submit the change.' % publisher,
      '[it] Confirm Submission',
      '[it] Cancel']


@pytest.mark.django_db
@pytest.mark.parametrize('years, side, limit', [
    ((1960, 1965), 'before the first year', 1970),
    ((2003, 2005), 'after the last year', 2000)])
def test_each_reason_is_one_phrase_to_translate(client, indexer, series,
                                                italian, years, side, limit):
    '''Year Began and Year Ended each have their own whole phrase to
    translate, before the first year and after the last year.'''
    changeset = _open_change(series, indexer, year_began=years[0],
                             year_ended=years[1], is_current=False)
    url = _submit(client, indexer,
                  changeset).wsgi_request.get_full_path()

    page = client.get(url + '?lang=it').content.decode()

    reason = '[it] %s %d is ' + '%s %d of the publisher' % (side, limit)
    assert '%s; %s.' % (reason % ('Year Began', years[0]),
                        reason % ('Year Ended', years[1])) \
        in ' '.join(page.split())


@pytest.mark.django_db
def test_each_tab_stop_of_the_question_is_confirm_or_cancel(
        client, indexer, series):
    '''With the keyboard, each control that the Tab key reaches sends
    Confirm or Cancel, so that Enter never asks the question again.'''
    changeset = _open_change(series, indexer, year_began=1965)

    page = _submit(client, indexer, changeset).content.decode()

    assert _confirm_form(page)['tab_stops'] == ['confirm', 'cancel']


@pytest.mark.django_db
def test_submit_at_once_when_years_inside(client, indexer, series):
    '''Years inside the publisher years: no question.'''
    changeset = _open_change(series, indexer, year_began=1975)

    _assert_submitted(_submit(client, indexer, changeset), changeset)


@pytest.mark.django_db
def test_no_question_when_change_leaves_years_alone(client, indexer,
                                                    series):
    '''A series already outside, whose change edits only the name.'''
    series.year_began = 1965
    series.save()
    changeset = _open_change(series, indexer, name='A Renamed Series')

    _assert_submitted(_submit(client, indexer, changeset), changeset)


@pytest.mark.django_db
def test_no_question_for_uncertain_year(client, indexer, series):
    '''An uncertain Year Began is a best guess: no question.'''
    changeset = _open_change(series, indexer, year_began=1965,
                             year_began_uncertain=True)

    _assert_submitted(_submit(client, indexer, changeset), changeset)


@pytest.mark.django_db
def test_submit_asks_for_added_series(client, indexer, series_add_values,
                                      series):
    '''An added series with a Year Ended after the publisher's last year.'''
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['series'])
    values = dict(series_add_values, year_ended=2005, is_current=False)
    publisher = values.pop('publisher')
    values.pop('keywords')
    revision = SeriesRevision(**values)
    revision.save_added_revision(changeset=changeset, publisher=publisher)

    response = _submit(client, indexer, changeset)

    _assert_asks(response, changeset)
    assert 'Year Ended 2005 is after the last year 2000 of the ' \
        'publisher' in response.content.decode()


@pytest.mark.django_db
def test_submit_asks_when_publisher_changes(client, indexer, any_country,
                                            series):
    '''The series moves to a publisher whose years leave its years out.'''
    series.year_began = 1985
    series.year_ended = 1988
    series.is_current = False
    series.save()
    other = Publisher.objects.create(
      name='Other Test Publisher', country=any_country, year_began=1990,
      year_ended=2000)
    changeset = _open_change(series, indexer, publisher=other)

    response = _submit(client, indexer, changeset)

    _assert_asks(response, changeset)
    assert 'Year Began 1985 is before the first year 1990 of the ' \
        'publisher' in response.content.decode()


@pytest.mark.django_db
def test_series_move_asks_on_its_own_page(client, indexer, any_country,
                                          series):
    '''The move to a publisher whose years leave the series out asks on
    the move page; its Confirm submits the change at once.'''
    series.year_began = 1985
    series.year_ended = 1988
    series.is_current = False
    series.save()
    other = Publisher.objects.create(
      name='Other Test Publisher', country=any_country, year_began=1990,
      year_ended=2000)
    changeset = _open_change(series, indexer)
    client.force_login(indexer)

    page = client.get(reverse(
      'move_series', kwargs={'series_revision_id':
                             changeset.seriesrevisions.get().id,
                             'publisher_id': other.id})).content.decode()

    assert 'Year Began 1985 is before the first year 1990 of the ' \
        'publisher' in page
    form = _confirm_form(page)
    response = client.post(form['action'],
                           {**form['hidden'],
                            'confirm': form['submit']['confirm']})
    _assert_submitted(response, changeset)


def _page_texts(page):
    """The title, the question and both buttons of a confirmation page."""
    return [' '.join(text.split()) for text in re.findall(
      '<title>(.*?)</title>.*?<h2>(.*?)</h2>.*?'
      'name="confirm">(.*?)</button>.*?name="cancel">(.*?)</button>',
      page, re.DOTALL)[0]]


@pytest.mark.django_db
def test_series_move_page_is_in_the_language_of_the_page(
        client, indexer, any_country, series, italian):
    '''The title, the question and both buttons of the move of a series
    are marked for translation, each as one phrase.'''
    other = Publisher.objects.create(
      name='Other Test Publisher', country=any_country, year_began=1950)
    changeset = _open_change(series, indexer)
    client.force_login(indexer)

    page = client.get(reverse(
      'move_series', kwargs={'series_revision_id':
                             changeset.seriesrevisions.get().id,
                             'publisher_id': other.id}) + '?lang=it'
    ).content.decode()

    assert _page_texts(page) == [
      'GCD :: [it] Confirm Series Move',
      '[it] Do you want to move %s to <a href="%s">%s</a> ?'
      % (series.full_name(), other.get_absolute_url(), other),
      '[it] Confirm move of series %s to publisher %s' % (series, other),
      '[it] Cancel']


@pytest.mark.django_db
def test_issue_move_page_is_in_the_language_of_the_page(
        client, indexer, any_added_issue, italian):
    '''The title, the question and both buttons of the move of an issue
    are marked for translation, each as one phrase.'''
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['issue'])
    revision = IssueRevision.clone(data_object=any_added_issue,
                                   changeset=changeset)
    other = Series.objects.get(id=any_added_issue.series_id)
    other.id = None
    other.name = 'Other Test Series'
    other.save()
    client.force_login(indexer)

    page = client.get(reverse(
      'move_issue', kwargs={'issue_revision_id': revision.id,
                            'series_id': other.id}) + '?lang=it'
    ).content.decode()

    assert _page_texts(page) == [
      'GCD :: [it] Confirm Issue Move',
      '[it] Do you want to move %s to %s ?'
      % (revision.full_name(), other.full_name()),
      '[it] Confirm move of issue %s to series %s' % (revision, other),
      '[it] Cancel']


@pytest.mark.django_db
def test_submit_asks_when_only_uncertain_box_changes(client, indexer,
                                                     series):
    '''A series already outside with an uncertain Year Began: a change
    that only clears the Uncertain box makes the year count, so it asks.'''
    series.year_began = 1965
    series.year_began_uncertain = True
    series.save()
    changeset = _open_change(series, indexer, year_began_uncertain=False)

    response = _submit(client, indexer, changeset)

    _assert_asks(response, changeset)
    assert 'Year Began 1965 is before the first year 1970 of the ' \
        'publisher' in response.content.decode()


@pytest.mark.django_db
def test_no_question_for_non_comics_series(client, indexer, series):
    '''The publisher years are those of its comics: the years of a
    non-comics series give no question.'''
    changeset = _open_change(series, indexer, year_began=1965,
                             is_comics_publication=False)

    _assert_submitted(_submit(client, indexer, changeset), changeset)


@pytest.mark.django_db
def test_submit_asks_when_series_becomes_a_comics_publication(
        client, indexer, series):
    '''A non-comics series already outside: a change that only ticks
    Comics publication makes its years count, so it asks.'''
    series.year_began = 1965
    series.is_comics_publication = False
    series.save()
    changeset = _open_change(series, indexer, is_comics_publication=True)

    _assert_asks(_submit(client, indexer, changeset), changeset)


@pytest.mark.django_db
def test_submit_names_both_years_outside(client, indexer, series):
    '''Both years outside: the question names each year, one after the
    other, separated by a semicolon.'''
    changeset = _open_change(series, indexer, year_began=1965,
                             year_ended=2005, is_current=False)

    response = _submit(client, indexer, changeset)

    _assert_asks(response, changeset)
    assert 'Year Began 1965 is before the first year 1970 of the ' \
        'publisher; Year Ended 2005 is after the last year 2000 of the ' \
        'publisher.' in response.content.decode()


@pytest.mark.django_db
def test_submit_at_once_for_other_change_type(client, indexer, series):
    '''A change of another type, here a publisher change, has no check
    of its own: it is submitted without a question.'''
    changeset = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['publisher'])
    revision = PublisherRevision.clone(data_object=series.publisher,
                                       changeset=changeset)
    revision.notes = 'Checked on the indicia'
    revision.save()

    _assert_submitted(_submit(client, indexer, changeset), changeset)


def _reload(client, response, sent):
    '''Loads the page of the question again, as the browser does: the
    address of the page gets the same request, a POST with its data.'''
    assert QUESTION in response.content.decode()
    request = response.wsgi_request
    if request.method == 'POST':
        return client.post(request.get_full_path(), sent)
    return client.get(request.get_full_path())


@pytest.mark.django_db
def test_reload_of_the_question_adds_one_series(client, indexer,
                                                any_language, series):
    '''A new series whose year raises the question is added once, also
    when the page of the question is loaded again. Its change gets the
    comment typed on the add page.'''
    indexer.indexer.max_reservations = 10
    indexer.indexer.save()
    client.force_login(indexer)
    url = reverse('add_series', kwargs={'publisher_id': series.publisher_id})
    sent = dict(rendered_form(client.get(url)), name='Added Once',
                year_began='1965', language=any_language.id,
                comments=COMMENT, add='')

    response = client.post(url, sent, follow=True)
    again = _reload(client, response, sent)

    added = Changeset.objects.filter(seriesrevisions__name='Added Once')
    assert added.count() == 1
    changeset = added.get()
    _assert_asks(again, changeset)
    form = _confirm_form(again.content.decode())
    response = client.post(form['action'],
                           {**form['hidden'],
                            'confirm': form['submit']['confirm']})
    _assert_submitted(response, changeset)
    assert changeset.comments.latest('id').text == COMMENT


@pytest.mark.django_db
def test_reload_of_the_question_adds_one_link(client, indexer, series):
    '''An external link added together with a year that raises the
    question is added once, also when the page of the question is loaded
    again.'''
    site = ExternalSite.objects.create(site='Link Site',
                                       matching='example.com')
    changeset = _open_change(series, indexer)
    client.force_login(indexer)
    page = client.get(reverse('edit', kwargs={'id': changeset.id}))
    sent = rendered_form(page)
    prefix = page.context['external_link_formset'].prefix
    sent.update({'year_began': '1965', 'comments': COMMENT, 'submit': '',
                 prefix + '-0-site': site.id,
                 prefix + '-0-link': 'https://example.com/series'})

    response = client.post(reverse('process', kwargs={'id': changeset.id}),
                           sent, follow=True)
    again = _reload(client, response, sent)

    assert changeset.externallinkrevisions.count() == 1
    _assert_asks(again, changeset)
    form = _confirm_form(again.content.decode())
    assert form['hidden']['comments'] == COMMENT


@pytest.mark.django_db
@pytest.mark.parametrize('button', ['confirm', 'cancel'])
def test_question_is_gone_after_its_answer(client, indexer, series, button):
    '''The address of the question shows no question once Confirm or
    Cancel has answered it, and the typed comment is kept no longer.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset).content.decode()
    form = _confirm_form(page)
    client.post(form['action'],
                {**form['hidden'], button: form['submit'][button]})

    response = client.get(form['action'])

    content = response.content.decode()
    assert QUESTION not in content
    assert COMMENT not in content
    assert 'only be accessed through the proper form' in content


@pytest.mark.django_db
def test_two_open_questions_keep_their_own_comments(
        client, indexer, series_add_values, series):
    '''Two changes wait for an answer, each in its own browser tab: a
    reload of the first shows the comment typed for the first.'''
    first = _open_change(series, indexer, year_began=1965)
    second = Changeset.objects.create(
      indexer=indexer, state=states.OPEN, change_type=CTYPES['series'])
    values = dict(series_add_values, year_began=1966)
    publisher = values.pop('publisher')
    values.pop('keywords')
    SeriesRevision(**values).save_added_revision(changeset=second,
                                                 publisher=publisher)
    page = _submit(client, indexer, first)
    _assert_asks(_submit(client, indexer, second,
                         comments='Checked in the indicia'), second)

    again = client.get(page.wsgi_request.get_full_path())

    form = _confirm_form(again.content.decode())
    assert form['hidden']['comments'] == COMMENT


@pytest.mark.django_db
def test_discarded_change_shows_no_question(client, indexer, series):
    '''The change is discarded while its question is open: a reload of the
    page asks nothing, since only an open change can be submitted.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset)
    _assert_asks(page, changeset)
    changeset.discard(discarder=indexer)

    response = client.get(page.wsgi_request.get_full_path())

    content = response.content.decode()
    assert QUESTION not in content
    assert 'only be accessed through the proper form' in content


@pytest.mark.django_db
def test_corrected_year_goes_back_to_the_change(client, indexer, series):
    '''The year is corrected while the question is open: a reload of the
    page has nothing to ask. It opens the change again, which shows the
    typed comment once, as after Cancel.'''
    changeset = _open_change(series, indexer, year_began=1965)
    page = _submit(client, indexer, changeset)
    _assert_asks(page, changeset)
    revision = changeset.seriesrevisions.get()
    revision.year_began = 1975
    revision.save()
    url = page.wsgi_request.get_full_path()

    response = client.get(url, follow=True)
    client.get(url)

    assert response.redirect_chain == [
      (reverse('edit', kwargs={'id': changeset.id}), 302)]
    assert response.content.decode().count(COMMENT) == 1
    assert changeset.comments.get().text == COMMENT
    changeset.refresh_from_db()
    assert changeset.state == states.OPEN
