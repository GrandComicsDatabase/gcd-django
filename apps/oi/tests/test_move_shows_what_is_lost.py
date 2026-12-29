"""The moves of an issue and of a series say what they remove, and the move
of an issue asks for its place in the new series."""

import html
import re

import pytest

from django.contrib.auth.models import User
from django.db import connection
from django.http import HttpResponse, QueryDict
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils.html import escape

from apps.gcd.models import (Brand, BrandUse, Cover, CreditType,
                             IndiciaPrinter, IndiciaPublisher, Issue, Printer,
                             Publisher, Series, STORY_TYPES)
from apps.gcd.models.issue import INDEXED, VCS_Codes
from apps.gcd.models.story import CREDIT_TYPES
from apps.oi import states
from apps.oi.models import (BiblioEntryRevision, Changeset, CTYPES,
                            IssueRevision, StoryRevision)
from apps.oi.views import _add_form_data, _add_formset_data

FLAGS = ('has_volume', 'has_issue_title', 'has_indicia_frequency',
         'has_indicia_printer', 'has_barcode', 'has_isbn', 'has_rating')


@pytest.fixture
def editor(client, any_indexer):
    """A logged in user who can move, submit and approve."""
    any_indexer.is_superuser = True
    any_indexer.save()
    any_indexer.indexer.max_reservations = 20
    any_indexer.indexer.save()
    client.force_login(any_indexer)
    return any_indexer


@pytest.fixture
def publisher(any_country):
    """A second publisher, with no brand emblem or indicia publisher."""
    return Publisher.objects.create(name='Target Publisher',
                                    country=any_country, year_began=1940)


def _series(like, publisher=None, **flags):
    """Return a new series, by default at the publisher of `like`, which
    shows all fields but those in flags."""
    values = {**dict.fromkeys(FLAGS, True), **flags}
    return Series.objects.create(
      name='Target Series', sort_name='Target Series', year_began=1990,
      country=like.country, language=like.language,
      publication_type=like.publication_type,
      publisher=publisher or like.publisher, **values)


def _issues(series, *numbers):
    """Add issues with these numbers to the end of the series."""
    start = series.issue_set.count()
    return [Issue.objects.create(series=series, number=number,
                                 sort_code=start + place)
            for place, number in enumerate(numbers)]


def _add_history(user, *issues):
    """Give the issues an approved revision: without it no issue can be
    reserved, neither alone nor with its series."""
    changeset = Changeset.objects.create(
      indexer=user, state=states.APPROVED, change_type=CTYPES['issue_add'])
    for issue in issues:
        revision = IssueRevision.objects.create(
          changeset=changeset, issue=issue, series=issue.series,
          number=issue.number, committed=True)
        revision.brand_emblem.set(issue.brand_emblem.all())


def _reserve(client, issue):
    """Reserve the issue on its page and return the revision."""
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'issue', 'id': issue.id}))
    return IssueRevision.objects.get(issue=issue,
                                     changeset__state=states.OPEN)


def _reserve_two(client, first, second):
    """Reserve both issues in one change and return their revisions."""
    client.post(reverse('reserve_two_issues',
                        kwargs={'issue_one_id': first.id,
                                'issue_two_id': second.id}))
    changeset = Changeset.objects.get(change_type=CTYPES['two_issues'],
                                      state=states.OPEN)
    return [changeset.issuerevisions.get(issue=issue)
            for issue in (first, second)]


def _reserve_series(client, series):
    """Reserve the series on its page and return the revision."""
    client.post(reverse('reserve_revision',
                        kwargs={'model_name': 'series', 'id': series.id}))
    return Changeset.objects.get(seriesrevisions__series=series,
                                 state=states.OPEN).seriesrevisions.get()


def _move_url(revision, series):
    """Return the address of the page which confirms the move."""
    return reverse('move_issue', kwargs={'issue_revision_id': revision.id,
                                         'series_id': series.id})


def _series_move_url(revision, publisher):
    """Return the address of the page which confirms the series move."""
    return reverse('move_series', kwargs={'series_revision_id': revision.id,
                                          'publisher_id': publisher.id})


def _get(client, url):
    """Return the text of the page."""
    response = client.get(url)
    assert response.status_code == 200
    return response.content.decode()


def _proposed_place(page):
    """Return the id preselected in the place field, '' for the first."""
    select = re.search(r'<select name="after".*?</select>', page, re.S)
    assert select, 'the page does not ask for the place'
    return re.search(r'<option value="(\d*)" selected', select[0])[1]


def _move(client, revision, series, after):
    """Confirm the move with the place chosen on the page."""
    url = _move_url(revision, series)
    _proposed_place(_get(client, url))
    response = client.post(url, {'comments': '',
                                 'after': after.id if after else ''})
    assert response.status_code == 302
    revision.refresh_from_db()
    assert revision.series == series
    assert revision.after == after


def _move_series(client, revision, publisher):
    """Confirm the move of the series, which submits the change."""
    client.post(_series_move_url(revision, publisher), {'comments': ''})
    revision.refresh_from_db()
    assert revision.publisher == publisher
    assert revision.changeset.state == states.PENDING


def _retract(client, changeset):
    """Take the submitted change back to work on it again."""
    client.post(reverse('retract', kwargs={'id': changeset.id}),
                {'comments': ''})
    assert Changeset.objects.get(id=changeset.id).state == states.OPEN


def _approve(changeset, approver):
    """Submit the change, if it is still open, assign and approve it."""
    approver = User.objects.get(id=approver.id)
    if Changeset.objects.get(id=changeset.id).state == states.OPEN:
        Changeset.objects.get(id=changeset.id).submit(notes='')
    for step in (lambda c: c.assign(approver=approver, notes=''),
                 lambda c: c.approve(notes='')):
        step(Changeset.objects.get(id=changeset.id))
    assert Changeset.objects.get(id=changeset.id).state == states.APPROVED


def _close(client, changeset, approver, end):
    """Approve or discard the change; end is 'approved' or 'discarded'."""
    if end == 'approved':
        _approve(changeset, approver)
        return
    client.post(reverse('confirm_discard', kwargs={
      'id': changeset.id, 'has_comment': 0}), {'discard': '', 'comments': ''})
    assert Changeset.objects.get(id=changeset.id).state == states.DISCARDED


def _order(series):
    """Return the ids of the issues of the series in their order."""
    return list(series.active_issues().order_by('sort_code')
                      .values_list('id', flat=True))


def _ids(*issues):
    """Return the ids of the issues."""
    return [issue.id for issue in issues]


def _compare(client, changeset):
    """Return the page on which the approver compares the change, with one
    blank for each run of blanks and line ends, as a browser shows it."""
    page = _get(client, reverse('compare', kwargs={'id': changeset.id}))
    return ' '.join(page.split())


# what the move removes ------------------------------------------------------

@pytest.mark.django_db
def test_issue_move_names_the_removed_values(client, editor, publisher,
                                             any_added_issue):
    """Each removed name is on the page before the move is confirmed."""
    target = _series(any_added_issue.series, publisher)
    brand = any_added_issue.brand_emblem.get()
    revision = _reserve(client, any_added_issue)

    page = _get(client, _move_url(revision, target))

    for label, name in (('brand emblem', brand.name),
                        ('indicia publisher',
                         any_added_issue.indicia_publisher.name)):
        assert escape('The %s "%s" will be removed, as Target Publisher does '
                      'not have exactly one with this name.'
                      % (label, name)) in page
    _move(client, revision, target, None)
    assert not revision.brand_emblem.exists()
    assert revision.indicia_publisher is None


@pytest.mark.django_db
@pytest.mark.parametrize('namesakes, removed', [(1, False), (2, True)])
def test_issue_move_names_only_what_is_removed(
        client, editor, publisher, any_added_issue, namesakes, removed):
    """One namesake at the new publisher is taken, two are not."""
    target = _series(any_added_issue.series, publisher)
    for _number in range(namesakes):
        BrandUse.objects.create(
          publisher=publisher, emblem=Brand.objects.create(
            name=any_added_issue.brand_emblem.get().name))
        IndiciaPublisher.objects.create(
          name=any_added_issue.indicia_publisher.name, parent=publisher,
          country=publisher.country)
    revision = _reserve(client, any_added_issue)

    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)

    assert ('will be removed' in page) is removed
    assert revision.brand_emblem.exists() is not removed
    assert (revision.indicia_publisher is None) is removed


@pytest.mark.django_db
def test_issue_move_at_the_same_publisher_removes_nothing(
        client, editor, any_added_issue):
    """The emblem is kept, although no use of it is recorded there."""
    target = _series(any_added_issue.series)
    brand = any_added_issue.brand_emblem.get()
    BrandUse.objects.filter(emblem=brand).delete()
    revision = _reserve(client, any_added_issue)

    assert 'will be removed' not in _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    assert revision.brand_emblem.get() == brand


@pytest.mark.django_db
def test_issue_move_starts_from_what_the_editor_set(
        client, editor, any_added_issue):
    """The emblem which the editor chose before the move is not lost."""
    chosen = Brand.objects.create(name='Chosen Emblem')
    target = _series(any_added_issue.series)
    revision = _reserve(client, any_added_issue)
    revision.brand_emblem.set([chosen])
    revision.indicia_publisher = None
    revision.save()

    _move(client, revision, target, None)

    assert revision.brand_emblem.get() == chosen
    assert revision.indicia_publisher is None


@pytest.mark.django_db
@pytest.mark.parametrize('field, flag, label', [
    ('volume', 'has_volume', 'volume'),
    ('title', 'has_issue_title', 'title'),
    ('indicia_frequency', 'has_indicia_frequency', 'indicia frequency'),
    ('indicia_printer', 'has_indicia_printer', 'indicia printer'),
    ('barcode', 'has_barcode', 'barcode'),
    ('isbn', 'has_isbn', 'ISBN'),
    ('rating', 'has_rating', "publisher's age guidelines")])
def test_values_the_new_series_hides_are_listed(
        client, editor, any_country, any_added_issue, field, flag, label):
    """The editor and the approver read the value, not only its field."""
    issue = any_added_issue
    old_series = issue.series
    old_series.has_indicia_printer = True
    old_series.save()
    if field == 'indicia_printer':
        value = 'Hidden Printer'
        issue.indicia_printer.set([IndiciaPrinter.objects.create(
          name=value, country=any_country, parent=Printer.objects.create(
            name=value, country=any_country))])
    else:
        value = 'HiddenValue'
        setattr(issue, field, value)
        issue.save()
    target = _series(old_series, **{flag: False})
    revision = _reserve(client, issue)

    page = _get(client, _move_url(revision, target))

    assert escape('The series %s does not show the %s of this issue.'
                  % (target, label)) in page
    assert escape('The %s "%s" will be kept, but not shown.'
                  % (label, value)) in page
    assert page.count('will be kept, but not shown') == 1
    _move(client, revision, target, None)
    assert '<li>%s: %s</li>' % (escape(label), value) in \
        _compare(client, revision.changeset)


@pytest.mark.django_db
def test_all_indicia_printers_of_the_issue_are_listed(
        client, editor, any_country, any_added_issue):
    """An issue can have more than one, each is named."""
    old_series = any_added_issue.series
    old_series.has_indicia_printer = True
    old_series.save()
    printer = Printer.objects.create(name='Printer', country=any_country)
    any_added_issue.indicia_printer.set([
      IndiciaPrinter.objects.create(name=name, country=any_country,
                                    parent=printer)
      for name in ('First Printer', 'Second Printer')])
    target = _series(old_series, has_indicia_printer=False)
    revision = _reserve(client, any_added_issue)
    printers = 'First Printer; Second Printer'

    assert escape('The indicia printer "%s" will be kept, but not shown.'
                  % printers) in _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    assert '<li>indicia printer: %s</li>' % printers in \
        _compare(client, revision.changeset)


@pytest.mark.django_db
@pytest.mark.parametrize('volume, shown_before', [('', True), ('7', False)])
def test_what_the_move_does_not_hide_is_not_listed(
        client, editor, any_added_issue, volume, shown_before):
    """No value, or one which the old series does not show either."""
    old_series = any_added_issue.series
    old_series.has_volume = shown_before
    old_series.save()
    any_added_issue.volume = volume
    any_added_issue.save()
    target = _series(old_series, has_volume=False)
    revision = _reserve(client, any_added_issue)

    page = _get(client, _move_url(revision, target))

    assert 'Confirm move of issue' in page
    assert 'will be kept, but not shown' not in page


def _set_value(issue, field, value):
    """Give the issue or its revision this value alone in the field."""
    if field == 'indicia_printer':
        country = issue.series.country
        issue.indicia_printer.set([IndiciaPrinter.objects.create(
          name=value, country=country, parent=Printer.objects.create(
            name=value, country=country))] if value else [])
    else:
        setattr(issue, field, value)
        issue.save()


def _set_stored_values(issue, **values):
    """Give the issue and its approved revision these values."""
    for one in (issue, issue.revisions.get()):
        for field, value in values.items():
            _set_value(one, field, value)


def _stored_value(issue, field):
    """Return the value of the field in the database."""
    issue.refresh_from_db()
    if field == 'indicia_printer':
        return issue.indicia_printer.get().name
    return getattr(issue, field)


def _set_flags(series, **flags):
    """Let the series show all fields but those in flags."""
    Series.objects.filter(id=series.id).update(
      **{**dict.fromkeys(FLAGS, True), **flags})
    series.refresh_from_db()


def _add_about_comics(user, issue, *entries):
    """Give the issue approved "about comics" sequences, each a dict."""
    changeset = Changeset.objects.create(
      indexer=user, state=states.APPROVED, change_type=CTYPES['issue'])
    for number, entry in enumerate(entries):
        revision = BiblioEntryRevision.objects.create(
          changeset=changeset, issue=issue, sequence_number=number,
          type_id=STORY_TYPES['about comics'], no_editing=True, **entry)
        StoryRevision.objects.get(id=revision.id).commit_to_display()


FIELDS = [
    ('volume', 'has_volume', 'volume'),
    ('title', 'has_issue_title', 'title'),
    ('indicia_frequency', 'has_indicia_frequency', 'indicia frequency'),
    ('indicia_printer', 'has_indicia_printer', 'indicia printer'),
    ('barcode', 'has_barcode', 'barcode'),
    ('isbn', 'has_isbn', 'ISBN'),
    ('rating', 'has_rating', "publisher's age guidelines")]
SEQUENCES = 'pages, DOI and abstract of the sequences'


@pytest.mark.django_db
@pytest.mark.parametrize('shown_before, message, compare_text', [
    (True, 'will be kept, but not shown.', 'The new series does not show'),
    (False, 'will become visible.',
     'Unlike the old series, the new series shows')])
def test_the_data_of_about_comics_sequences_is_listed(
        client, editor, any_added_issue, shown_before, message,
        compare_text):
    """By the titles of the sequences which have pages, DOI or abstract,
    while the change is open."""
    issue = any_added_issue
    _set_flags(issue.series, has_about_comics=shown_before)
    _add_about_comics(editor, issue, {'title': 'Has Pages', 'page_began': 5},
                      {'title': 'Has Nothing'}, {'doi': '10.1000/1'},
                      {'title': 'Has <Abstract>', 'abstract': 'Text'})
    target = _series(issue.series, has_about_comics=not shown_before)
    revision = _reserve(client, issue)
    titles = 'Has Pages; [no title indexed]; Has <Abstract>'

    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    compare = _compare(client, revision.changeset)
    _approve(revision.changeset, editor)

    assert escape('The %s "%s" %s' % (SEQUENCES, titles, message)) in page
    sentence = '%s the <span class="comparison_highlight">%s</span>' % (
      compare_text, SEQUENCES)
    item = '<li>%s: %s</li>' % (SEQUENCES, escape(titles))
    assert sentence in compare and item in compare
    closed = _compare(client, revision.changeset)
    assert sentence not in closed and item not in closed


@pytest.mark.django_db
def test_only_sequences_from_before_the_change_become_visible(
        client, editor, any_added_issue):
    """A sequence which the change adds or deletes was not hidden there."""
    issue = any_added_issue
    _set_flags(issue.series)
    _add_about_comics(editor, issue, {'title': 'Old', 'page_began': 5},
                      {'title': 'Deleted', 'page_began': 6})
    target = _series(issue.series, has_about_comics=True)
    revision = _reserve(client, issue)
    revision.changeset.storyrevisions.filter(title='Deleted').update(
      deleted=True)
    BiblioEntryRevision.objects.create(
      changeset=revision.changeset, issue=issue, sequence_number=9,
      type_id=STORY_TYPES['about comics'], title='Added', page_began=7)

    page = _get(client, _move_url(revision, target))

    assert escape('The %s "Old" will become visible.' % SEQUENCES) in page


@pytest.mark.django_db
def test_queries_do_not_grow_with_the_sequences(client, editor,
                                                any_added_issue):
    """Many "about comics" sequences are read as fast as one."""
    target = _series(any_added_issue.series, has_about_comics=True)
    _add_about_comics(editor, any_added_issue, {'page_began': 1})
    revision = _reserve(client, any_added_issue)
    url = _move_url(revision, target)
    _get(client, url)
    with CaptureQueriesContext(connection) as before:
        _get(client, url)
    Changeset.objects.get(id=revision.changeset.id).discard(discarder=editor)
    _add_about_comics(editor, any_added_issue, *(
      {'title': 'Number %d' % number, 'page_began': 1}
      for number in range(20)))
    url = _move_url(_reserve(client, any_added_issue), target)

    with CaptureQueriesContext(connection) as after:
        page = _get(client, url)

    assert 'Number 19' in page
    assert len(after) == len(before)


@pytest.mark.django_db
@pytest.mark.parametrize('field, flag, label', FIELDS)
def test_values_which_the_new_series_shows_are_listed(
        client, editor, any_added_issue, field, flag, label):
    """What the old series hides appears with the move: the editor and the
    approver read the value while the change is open."""
    issue = any_added_issue
    _set_flags(issue.series, **{flag: False})
    if hasattr(issue, 'no_%s' % field):
        _set_stored_values(issue, **{'no_%s' % field: False})
    _set_stored_values(issue, **{field: 'ShownValue'})
    target = _series(issue.series)
    revision = _reserve(client, issue)

    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    compare = _compare(client, revision.changeset)
    _approve(revision.changeset, editor)

    assert escape('The %s "ShownValue" will become visible.' % label) in page
    assert page.count('will become visible') == 1
    assert 'does not show the' not in page
    assert ('Unlike the old series, the new series shows the <span '
            'class="comparison_highlight">%s</span> of this issue.'
            % escape(label)) in compare
    item = '<li>%s: ShownValue</li>' % escape(label)
    assert item in compare
    closed = _compare(client, revision.changeset)
    assert 'Unlike the old series' not in closed and item not in closed
    assert _stored_value(issue, field) == 'ShownValue'


@pytest.mark.django_db
@pytest.mark.parametrize('flag, values', [
    ('has_volume', {'volume': '', 'no_volume': False}),
    ('has_volume', {'volume': '7', 'no_volume': True}),
    ('has_volume', {'volume': '7', 'no_volume': False,
                    'display_volume_with_number': True}),
    ('has_indicia_frequency', {'indicia_frequency': 'monthly',
                               'no_indicia_frequency': True}),
    ('has_barcode', {'barcode': '12345', 'no_barcode': True}),
    ('has_isbn', {'isbn': '12345', 'no_isbn': True})])
def test_a_value_which_does_not_appear_is_not_listed(
        client, editor, any_added_issue, flag, values):
    """None, one which the issue itself hides, and one which its number
    shows in every series."""
    _set_flags(any_added_issue.series, **{flag: False})
    _set_stored_values(any_added_issue, **values)
    target = _series(any_added_issue.series)
    revision = _reserve(client, any_added_issue)

    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)

    assert 'Confirm move of issue' in page
    assert 'will become visible' not in page
    assert 'Unlike the old series' not in _compare(client,
                                                   revision.changeset)


@pytest.mark.django_db
@pytest.mark.parametrize('stored, edited', [('', '7'), ('7', '')])
def test_an_edit_after_the_move_does_not_appear(
        client, editor, any_added_issue, stored, edited):
    """The old series did not hide a value which the editor adds there,
    and one which the editor removes is not shown."""
    _set_flags(any_added_issue.series, has_volume=False)
    _set_stored_values(any_added_issue, volume=stored, no_volume=False)
    revision = _reserve(client, any_added_issue)
    _move(client, revision, _series(any_added_issue.series), None)
    _set_value(revision, 'volume', edited)

    compare = _compare(client, revision.changeset)

    assert 'moved from' in compare
    assert 'Unlike the old series' not in compare


@pytest.mark.django_db
@pytest.mark.parametrize('end', ['approved', 'discarded'])
def test_a_value_removed_before_the_move_is_kept(client, editor,
                                                 any_added_issue, end):
    """The new series does not have the field, so the removal is not
    saved: the page names the value which stays, not an empty one, and the
    page of the closed change names its field."""
    _set_stored_values(any_added_issue, volume='7', no_volume=False)
    target = _series(any_added_issue.series, has_volume=False)
    revision = _reserve(client, any_added_issue)
    _set_value(revision, 'volume', '')

    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    _close(client, revision.changeset, editor, end)
    closed = _compare(client, revision.changeset)

    assert escape('The volume "7" will be kept, but not shown.') in page
    assert 'will not be saved' not in page
    assert _stored_value(any_added_issue, 'volume') == '7'
    assert ('The new series does not show the <span class="comparison_'
            'highlight">volume</span> of this issue.') in closed
    assert '<li>volume' not in closed


@pytest.mark.django_db
def test_printers_removed_before_the_move_are_not_named(client, editor,
                                                        any_added_issue):
    """They are saved in every series, so the issue has none any more."""
    issue = any_added_issue
    _set_flags(issue.series)
    _set_stored_values(issue, indicia_printer='Old Printer')
    revision = _reserve(client, issue)
    assert revision.indicia_printer.get().name == 'Old Printer'
    _set_value(revision, 'indicia_printer', '')
    _move(client, revision,
          _series(issue.series, has_indicia_printer=False), None)

    _approve(revision.changeset, editor)

    assert not issue.indicia_printer.exists()
    assert 'of this issue.' not in _compare(client, revision.changeset)


@pytest.mark.django_db
@pytest.mark.parametrize('end', ['approved', 'discarded'])
def test_a_closed_move_names_only_the_hidden_fields(
        client, editor, any_added_issue, end):
    """Not the values, which later changes of the issue can change, nor
    what the change did not save or what the new series shows."""
    issue = any_added_issue
    own = issue.series
    _set_flags(own, has_issue_title=False)
    _set_stored_values(issue, volume='7', no_volume=False, title='Name')
    revision = _reserve(client, issue)
    _set_value(revision, 'volume', '8')
    target = _series(own, has_volume=False)
    _move(client, revision, target, None)
    page = _compare(client, revision.changeset)
    for text in ('<li>volume: 7</li>', '<li>volume: 8</li>',
                 '<li>title: Name</li>', 'The change does not save the',
                 'Unlike the old series'):
        assert text in page

    _close(client, revision.changeset, editor, end)
    pages = [_compare(client, revision.changeset)]
    later = _reserve(client, issue)
    _set_value(later, 'volume', '9')
    if end == 'approved':
        _move(client, later, own, None)
    _approve(later.changeset, editor)
    assert _stored_value(issue, 'volume') == '9'
    pages.append(_compare(client, revision.changeset))
    # the issue is in its first series again: a move from there once more
    again = _reserve(client, issue)
    _move(client, again, target, None)
    _approve(again.changeset, editor)
    pages.append(_compare(client, revision.changeset))

    for page in pages:
        assert ' moved from ' in page
        assert ('The new series does not show the <span class="comparison_'
                'highlight">volume</span> of this issue.') in page
        assert '<li>volume' not in page and '<li>title' not in page
        assert 'does not save' not in page
        assert 'Unlike the old series' not in page


@pytest.mark.django_db
@pytest.mark.parametrize('end', ['approved', 'discarded'])
def test_a_closed_move_names_a_value_which_has_no_history(
        client, editor, any_added_issue, end):
    """The issue has a volume, but its approved revision has none."""
    _set_value(any_added_issue, 'volume', '7')
    assert any_added_issue.revisions.get().volume == ''
    revision = _reserve(client, any_added_issue)
    _move(client, revision,
          _series(any_added_issue.series, has_volume=False), None)

    _close(client, revision.changeset, editor, end)

    assert ('The new series does not show the <span class="comparison_'
            'highlight">volume</span> of this issue.') in _compare(
              client, revision.changeset)


def _move_without_saving(client, editor, issue, kept, edited):
    """Approve a move of the issue which has the volume `kept` to a series
    without volume, with the volume `edited`, which is not saved."""
    _set_flags(issue.series)
    _set_stored_values(issue, volume=kept, no_volume=False)
    revision = _reserve(client, issue)
    _set_value(revision, 'volume', edited)
    _move(client, revision, _series(issue.series, has_volume=False), None)
    _approve(revision.changeset, editor)
    assert _stored_value(issue, 'volume') == kept


@pytest.mark.django_db
@pytest.mark.parametrize('end', ['approved', 'discarded'])
def test_a_closed_move_lists_no_unsaved_value(client, editor,
                                              any_added_issue, end):
    """The approved revision of an earlier move has a value which the issue
    never got. The next move, which edits nothing, does not name it."""
    _move_without_saving(client, editor, any_added_issue, '7', '8')
    revision = _reserve(client, any_added_issue)
    _move(client, revision,
          _series(any_added_issue.series, has_volume=False), None)

    _close(client, revision.changeset, editor, end)

    assert 'of this issue.' not in _compare(client, revision.changeset)


@pytest.mark.django_db
@pytest.mark.parametrize('end', ['approved', 'discarded'])
def test_a_closed_move_lists_nothing_as_shown(client, editor,
                                              any_added_issue, end):
    """The issue had no volume which the old series could hide."""
    own = any_added_issue.series
    _move_without_saving(client, editor, any_added_issue, '', '8')
    revision = _reserve(client, any_added_issue)
    _set_value(revision, 'volume', '9')
    _move(client, revision, own, None)

    _close(client, revision.changeset, editor, end)

    assert 'of this issue.' not in _compare(client, revision.changeset)


@pytest.mark.django_db
def test_a_closed_move_does_not_name_a_volume_which_the_number_shows(
        client, editor, any_added_issue):
    """The number of the issue has it in every series."""
    _set_stored_values(any_added_issue, volume='7', no_volume=False,
                       display_volume_with_number=True, title='Name')
    revision = _reserve(client, any_added_issue)
    _move(client, revision, _series(any_added_issue.series, has_volume=False,
                                    has_issue_title=False), None)

    _approve(revision.changeset, editor)

    assert ('The new series does not show the <span class="comparison_'
            'highlight">title</span> of this issue.') in _compare(
              client, revision.changeset)


@pytest.mark.django_db
def test_an_edit_which_was_not_saved_is_not_listed_as_kept(
        client, editor, any_added_issue):
    """The approved revision of an earlier move has a value which the issue
    never got: the next move names the one of the issue."""
    _set_stored_values(any_added_issue, volume='7', no_volume=False)
    between = _series(any_added_issue.series, has_volume=False)
    first = _reserve(client, any_added_issue)
    _set_value(first, 'volume', '8')
    _move(client, first, between, None)
    _approve(first.changeset, editor)
    _set_flags(between)
    second = _reserve(client, any_added_issue)
    _move(client, second, _series(between, has_volume=False), None)

    compare = _compare(client, second.changeset)

    assert _stored_value(any_added_issue, 'volume') == '7'
    assert '<li>volume: 7</li>' in compare
    assert 'The change does not save' not in compare


@pytest.mark.django_db
def test_a_volume_which_was_never_saved_does_not_become_visible(
        client, editor, any_added_issue):
    """The approved revision of an earlier move has one, the issue has not:
    what the next change adds was not hidden before."""
    issue = any_added_issue
    _set_stored_values(issue, volume='', no_volume=False)
    own = issue.series
    first = _reserve(client, issue)
    _set_value(first, 'volume', '8')
    _move(client, first, _series(own, has_volume=False), None)
    _approve(first.changeset, editor)
    second = _reserve(client, issue)
    _set_value(second, 'volume', '9')
    _move(client, second, own, None)

    page = _compare(client, second.changeset)

    assert ' moved from ' in page
    assert '<li>volume: ' not in page


@pytest.mark.django_db
def test_a_volume_which_the_number_shows_is_not_hidden(client, editor,
                                                       any_added_issue):
    """The number of the issue has it in every series."""
    _set_stored_values(any_added_issue, volume='7', no_volume=False,
                       display_volume_with_number=True)
    target = _series(any_added_issue.series, has_volume=False)
    revision = _reserve(client, any_added_issue)

    page = _get(client, _move_url(revision, target))

    assert 'v7#42' in page
    assert 'will be kept, but not shown' not in page


@pytest.mark.django_db
@pytest.mark.parametrize('stored', ['OldValue', ''])
@pytest.mark.parametrize('field, flag, label', FIELDS)
def test_the_pages_say_what_an_edit_before_the_move_leaves(
        client, editor, any_added_issue, field, flag, label, stored):
    """A field which the new series does not have keeps its value of before
    the change. Only the printers are saved in every series."""
    issue = any_added_issue
    _set_flags(issue.series)
    _set_stored_values(issue, **{field: stored})
    target = _series(issue.series, **{flag: False})
    revision = _reserve(client, issue)
    _set_value(revision, field, 'NewValue')
    is_saved = field == 'indicia_printer'
    kept = 'NewValue' if is_saved else stored

    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    compare = _compare(client, revision.changeset)
    _approve(revision.changeset, editor)

    assert _stored_value(issue, field) == kept
    assert escape('The series %s does not show the %s of this issue.'
                  % (target, label)) in page
    assert (escape('The %s "%s" will be kept, but not shown.'
                   % (label, kept)) in page) is bool(kept)
    assert (escape('The %s "NewValue" will not be saved.' % label)
            in page) is not is_saved
    assert ('<li>%s: %s</li>' % (escape(label), kept)
            in compare) is bool(kept)
    assert ('The change does not save the <span class="comparison_'
            'highlight">%s</span> of this issue.' % escape(label)
            in compare) is not is_saved
    assert '<li>%s: NewValue</li>' % escape(label) in compare
    closed = _compare(client, revision.changeset)
    assert ('The new series does not show the <span class="comparison_'
            'highlight">%s</span> of this issue.' % escape(label)) in closed
    assert 'The change does not save' not in closed
    assert '<li>%s: ' % escape(label) not in closed


@pytest.mark.django_db
def test_the_second_move_of_an_issue_starts_from_its_own_series(
        client, editor, any_added_issue):
    """The change moves the issue once, from where it is now: what the
    series between hides or shows does not count."""
    issue = any_added_issue
    _set_flags(issue.series, has_volume=False)
    _set_stored_values(issue, volume='1', no_volume=False, title='Name')
    between = _series(issue.series, has_volume=True, has_issue_title=False)
    last = _series(issue.series)
    revision = _reserve(client, issue)
    _move(client, revision, between, None)
    revision.volume = '2'
    revision.save()

    page = _get(client, _move_url(revision, last))
    back = _get(client, _move_url(revision, issue.series))
    _move(client, revision, last, None)
    compare = _compare(client, revision.changeset)
    _approve(revision.changeset, editor)

    assert escape('The volume "2" will become visible.') in page
    assert page.count('will become visible') == 1
    assert '<li>volume: 2</li>' in compare
    assert 'title: Name' not in compare
    assert _stored_value(issue, 'volume') == '2'
    assert escape('The volume "2" will not be saved.') in back
    assert 'will become visible' not in back
    assert 'will be kept' not in back


@pytest.mark.django_db
def test_an_issue_moved_back_is_not_listed_as_moved(client, editor,
                                                    any_added_issue):
    """Also with an edit which only the series between could save."""
    own = any_added_issue.series
    _set_flags(own, has_volume=False)
    revision = _reserve(client, any_added_issue)
    _move(client, revision, _series(own), None)
    assert 'moved from' in _compare(client, revision.changeset)
    _set_value(revision, 'volume', '2')
    client.post(_move_url(revision, own), {'comments': ''})
    revision.refresh_from_db()
    assert revision.series == own

    assert 'moved from' not in _compare(client, revision.changeset)


@pytest.mark.django_db
def test_only_the_sequences_of_the_moved_issue_are_listed(client, editor,
                                                          any_added_issue):
    """Not those of the other issue in the change."""
    _set_flags(any_added_issue.series, has_about_comics=True)
    second, = _issues(any_added_issue.series, '43')
    _add_history(editor, second)
    for issue, title in ((any_added_issue, 'Own'), (second, 'Other')):
        _add_about_comics(editor, issue, {'title': title, 'page_began': 5})
    revision, _other = _reserve_two(client, any_added_issue, second)
    target = _series(any_added_issue.series, has_about_comics=False)

    page = _get(client, _move_url(revision, target))

    assert escape('The %s "Own" will be kept, but not shown.'
                  % SEQUENCES) in page


@pytest.mark.django_db
@pytest.mark.parametrize('stored, edited', [(True, False), (False, True)])
def test_the_edited_flag_of_the_issue_hides_its_value(
        client, editor, any_added_issue, stored, edited):
    """The "no volume" of this change counts, not the one from before."""
    issue = any_added_issue
    _set_flags(issue.series, has_volume=False)
    _set_stored_values(issue, volume='7', no_volume=stored)
    revision = _reserve(client, issue)
    revision.no_volume = edited
    revision.save()

    page = _get(client, _move_url(revision, _series(issue.series)))

    assert ('will become visible' in page) is not edited


def _add_sequences(user, issue, *sequences):
    """Give the issue approved sequences, each a dict."""
    changeset = Changeset.objects.create(
      indexer=user, state=states.APPROVED, change_type=CTYPES['issue'])
    for number, values in enumerate(sequences):
        StoryRevision.objects.create(
          changeset=changeset, issue=issue, sequence_number=number,
          no_editing=True, **{'type_id': STORY_TYPES['comic story'],
                              **values}).commit_to_display()
    issue.refresh_from_db()


def _comics_and_other(issue, comics_first, **flags):
    """Return the series of the issue and the one it moves to: one is a
    comics publication, the other is not."""
    _set_flags(issue.series, is_comics_publication=comics_first, **flags)
    return issue.series, _series(
      issue.series, is_comics_publication=not comics_first, **flags)


def _list_of_move(client, editor, revision, target):
    """Move the issue, approve the change and return the messages of the
    confirmation and the items of the compare page, which are gone after the
    approval."""
    page = _get(client, _move_url(revision, target))
    _move(client, revision, target, None)
    items = _cover_items(client, revision)
    _approve(revision.changeset, editor)
    assert _cover_items(client, revision) == []
    messages = re.findall(r'The [^<]*? (?:will be kept, but not shown|'
                          r'will become visible)\.', html.unescape(page))
    return messages, items


def _cover_items(client, revision):
    """Return the cover items of the compare page."""
    return re.findall(r'<li>(cover[^<]*: [^<]*)</li>', html.unescape(
      _compare(client, revision.changeset)))


@pytest.mark.django_db
@pytest.mark.parametrize('comics_first, message', [
    (True, 'will be kept, but not shown.'), (False, 'will become visible.')])
@pytest.mark.parametrize('covers, value', [(1, '1 image'), (2, '2 images')])
def test_the_cover_is_listed(client, editor, any_added_issue, comics_first,
                             message, covers, value):
    """Only a comics publication shows it for an issue with few comics."""
    issue = any_added_issue
    _own, target = _comics_and_other(issue, comics_first)
    for deleted in [False] * covers + [True]:
        Cover.objects.create(issue=issue, deleted=deleted)
    assert issue.has_covers() is comics_first

    lists = _list_of_move(client, editor, _reserve(client, issue), target)

    assert lists == (['The cover "%s" %s' % (value, message)],
                     ['cover: ' + value])
    issue = Issue.objects.get(id=issue.id)
    assert issue.has_covers() is not comics_first


@pytest.mark.django_db
@pytest.mark.parametrize('comics_first', [True, False])
@pytest.mark.parametrize('end', ['approved', 'discarded'])
def test_a_closed_move_does_not_list_the_cover(
        client, editor, any_added_issue, comics_first, end):
    """The images of the issue can change after it."""
    _own, target = _comics_and_other(any_added_issue, comics_first)
    Cover.objects.create(issue=any_added_issue)
    revision = _reserve(client, any_added_issue)
    _move(client, revision, target, None)
    assert _cover_items(client, revision) == ['cover: 1 image']

    _close(client, revision.changeset, editor, end)

    assert _cover_items(client, revision) == []
    Cover.objects.create(issue=any_added_issue)
    assert _cover_items(client, revision) == []


@pytest.mark.django_db
@pytest.mark.parametrize('both_comics, deleted', [
    (True, False), (False, False), (None, True)])
def test_a_cover_which_stays_as_it_is_is_not_listed(
        client, editor, any_added_issue, both_comics, deleted):
    """Two series of the same kind, or a deleted cover."""
    issue = any_added_issue
    _own, target = _comics_and_other(issue, both_comics is not False)
    if both_comics is not None:
        _set_flags(target, is_comics_publication=both_comics)
    Cover.objects.create(issue=issue, deleted=deleted)

    lists = _list_of_move(client, editor, _reserve(client, issue), target)

    assert lists == ([], [])


@pytest.mark.django_db
@pytest.mark.parametrize('comics_first', [True, False])
@pytest.mark.parametrize('stored, edited, uncertain, listed', [
    (4, 4, False, False), (3, 3, False, True), (3, 4, False, False),
    (4, 3, False, True), (30, 30, False, False), (30, 30, True, True),
    (None, None, False, True)])
def test_the_index_of_this_change_decides_on_the_cover(
        client, editor, any_added_issue, comics_first, stored, edited,
        uncertain, listed):
    """An issue of 40 pages shows its cover in each series from 4 pages of
    comics on, unless all is indexed and a page count is uncertain."""
    issue = any_added_issue
    _set_stored_values(issue, page_count=40, page_count_uncertain=False)
    _add_sequences(editor, issue, {'page_count': stored})
    _own, target = _comics_and_other(issue, comics_first)
    Cover.objects.create(issue=issue)
    revision = _reserve(client, issue)
    revision.changeset.storyrevisions.update(page_count=edited)
    revision.page_count_uncertain = uncertain
    revision.save()

    messages, items = _list_of_move(client, editor, revision, target)

    assert bool(messages) is bool(items) is listed
    if comics_first:
        assert Issue.objects.get(id=issue.id).has_covers() is not listed


@pytest.mark.django_db
def test_the_pages_of_the_sequences_in_the_change_are_added(
        client, editor, any_added_issue):
    """All that are not deleted, but no advertisements."""
    issue = any_added_issue
    _set_stored_values(issue, page_count=40, page_count_uncertain=False)
    advertisement = STORY_TYPES['ad']
    _add_sequences(editor, issue, {'page_count': 2}, {'page_count': 2},
                   {'page_count': 9, 'title': 'Deleted'},
                   {'page_count': 9, 'type_id': advertisement})
    _own, target = _comics_and_other(issue, True)
    Cover.objects.create(issue=issue)
    revision = _reserve(client, issue)
    stories = revision.changeset.storyrevisions
    stories.filter(title='Deleted').update(deleted=True)

    assert 'will be kept' not in _get(client, _move_url(revision, target))
    stories.exclude(title='Deleted').filter(sequence_number=0).update(
      page_count=1)
    # 3 of the 31 pages without the advertisement
    assert 'The cover "1 image" will be kept' in html.unescape(
      _get(client, _move_url(revision, target)))


@pytest.mark.django_db
def test_the_cover_of_an_issue_without_sequences_in_the_change(
        client, editor, any_added_issue):
    """A change which does not hold sequences keeps the stored index."""
    issue = any_added_issue
    _own, target = _comics_and_other(issue, True)
    Cover.objects.create(issue=issue)
    revision = _reserve(client, issue)
    Issue.objects.filter(id=issue.id).update(is_indexed=INDEXED['full'])

    lists = _list_of_move(client, editor, revision, target)

    assert lists == ([], [])
    assert Issue.objects.get(id=issue.id).has_covers()


@pytest.fixture
def variant(editor, any_added_issue):
    """A variant with other artwork of an issue of 40 pages."""
    _set_stored_values(any_added_issue, page_count=40,
                       page_count_uncertain=False)
    variant, = _issues(any_added_issue.series, any_added_issue.number)
    variant.variant_of = any_added_issue
    variant.variant_name = 'Shiny'
    variant.variant_cover_status = VCS_Codes.ARTWORK_DIFFERENCE
    variant.save()
    _add_history(editor, variant)
    variant.revisions.update(variant_of=any_added_issue)
    return variant


@pytest.mark.django_db
@pytest.mark.parametrize('comics_first', [True, False])
@pytest.mark.parametrize('stored, edited, listed', [
    (4, None, False), (3, None, True), (3, 4, False), (4, 3, True)])
def test_the_index_of_the_base_decides_on_the_cover_of_a_variant(
        client, editor, any_added_issue, variant, comics_first, stored,
        edited, listed):
    """Also when the change holds the base too and edits it."""
    _add_sequences(editor, any_added_issue, {'page_count': stored})
    _own, target = _comics_and_other(any_added_issue, comics_first)
    variant = Issue.objects.get(id=variant.id)
    Cover.objects.create(issue=variant)
    if edited:
        revision, _base = _reserve_two(client, variant, any_added_issue)
        revision.changeset.storyrevisions.update(page_count=edited)
    else:
        revision = _reserve(client, variant)

    messages, items = _list_of_move(client, editor, revision, target)

    assert bool(messages) is bool(items) is listed
    if comics_first:
        assert Issue.objects.get(id=variant.id).has_covers() is not listed


@pytest.mark.django_db
@pytest.mark.parametrize('base_covers', [0, 1])
def test_a_variant_with_the_cover_of_its_base(
        client, editor, any_added_issue, variant, base_covers):
    """It shows the image of the base, which the new series hides too."""
    _own, target = _comics_and_other(any_added_issue, True)
    Issue.objects.filter(id=variant.id).update(
      variant_cover_status=VCS_Codes.NO_DIFFERENCE)
    for _number in range(base_covers):
        Cover.objects.create(issue=any_added_issue)
    revision = _reserve(client, variant)

    lists = _list_of_move(client, editor, revision, target)

    listed = ['cover: 1 image'] * base_covers
    assert lists[1] == listed
    assert len(lists[0]) == base_covers
    assert not Issue.objects.get(id=variant.id).has_covers()


@pytest.mark.django_db
@pytest.mark.parametrize('comics_first', [True, False])
@pytest.mark.parametrize('pages, about_comics, listed', [
    (3, False, True), (30, False, True), (3, True, True), (30, True, False)])
def test_the_cover_sequence_of_a_variant_is_listed(
        client, editor, any_added_issue, variant, comics_first, pages,
        about_comics, listed):
    """Shown by a comics publication, and by a series with "about comics"
    data for an issue with full index."""
    _add_sequences(editor, any_added_issue, {'page_count': pages})
    cover = {'type_id': STORY_TYPES['cover'], 'title': 'Shiny Cover'}
    _add_sequences(editor, variant, cover)
    _own, target = _comics_and_other(any_added_issue, comics_first,
                                     has_about_comics=about_comics)
    variant = Issue.objects.get(id=variant.id)
    shown_before = bool(variant.shown_stories()[0])

    lists = _list_of_move(client, editor, _reserve(client, variant), target)

    items = ['cover sequence: Shiny Cover'] * listed
    assert lists[1] == items
    assert lists[0] == ['The cover sequence "Shiny Cover" will %s.' % (
      'be kept, but not shown' if comics_first else 'become visible')
      ] * listed
    shown = bool(Issue.objects.get(id=variant.id).shown_stories()[0])
    assert (shown != shown_before) is listed


@pytest.mark.django_db
@pytest.mark.parametrize('status, comics_first, is_new', [
    (VCS_Codes.ONLY_SCAN_DIFFERENCE, True, False),
    (VCS_Codes.ARTWORK_DIFFERENCE, False, True)])
def test_a_cover_sequence_which_was_not_shown_or_hidden_is_not_listed(
        client, editor, variant, status, comics_first, is_new):
    """The variant shows the one of its base, or the change adds it."""
    _own, target = _comics_and_other(variant, comics_first)
    Issue.objects.filter(id=variant.id).update(variant_cover_status=status)
    cover = {'type_id': STORY_TYPES['cover'], 'title': 'Shiny Cover'}
    if not is_new:
        _add_sequences(editor, variant, cover)
    revision = _reserve(client, variant)
    if is_new:
        StoryRevision.objects.create(changeset=revision.changeset,
                                     issue=variant, sequence_number=0,
                                     no_editing=True, **cover)

    assert _list_of_move(client, editor, revision, target) == ([], [])


@pytest.mark.django_db
def test_the_cover_sequence_of_a_variant_which_gets_its_own_is_listed(
        client, editor, variant):
    """The change says that the artwork is different and adds the cover."""
    _own, target = _comics_and_other(variant, True)
    Issue.objects.filter(id=variant.id).update(
      variant_cover_status=VCS_Codes.ONLY_SCAN_DIFFERENCE)
    revision = _reserve(client, variant)
    revision.variant_cover_status = VCS_Codes.ARTWORK_DIFFERENCE
    revision.save()
    StoryRevision.objects.create(
      changeset=revision.changeset, issue=variant, sequence_number=0,
      no_editing=True, type_id=STORY_TYPES['cover'], title='Shiny Cover')

    _messages, items = _list_of_move(client, editor, revision, target)

    assert items == ['cover sequence: Shiny Cover']


@pytest.mark.django_db
@pytest.mark.parametrize('pages, listed', [(3, False), (30, True)])
def test_a_move_between_two_series_which_are_not_comics(
        client, editor, any_added_issue, variant, pages, listed):
    """Neither shows the image of the base, and "about comics" data shows
    the cover sequence only for an issue with full index."""
    _add_sequences(editor, any_added_issue, {'page_count': pages})
    Cover.objects.create(issue=any_added_issue)
    _add_sequences(editor, variant, {'type_id': STORY_TYPES['cover'],
                                     'title': 'Shiny Cover'})
    own = _series(variant.series, is_comics_publication=False)
    target = _series(variant.series, is_comics_publication=False,
                     has_about_comics=True)
    _set_flags(variant.series, is_comics_publication=True)
    Issue.objects.filter(id=variant.id).update(series=own)
    variant.revisions.update(series=own)
    revision = _reserve(client, variant)

    lists = _list_of_move(client, editor, revision, target)

    items = ['cover sequence: Shiny Cover'] * listed
    assert lists[1] == items

    Issue.objects.filter(id=variant.id).update(
      series=own, variant_cover_status=VCS_Codes.NO_DIFFERENCE)
    page = _get(client, _move_url(_reserve(client, variant), target))
    assert 'The cover "' not in html.unescape(page)


@pytest.mark.django_db
def test_the_cover_sequence_of_a_base_issue_is_not_listed(
        client, editor, any_added_issue):
    """Each series shows it, only at another place of the page."""
    _own, target = _comics_and_other(any_added_issue, True)
    _add_sequences(editor, any_added_issue,
                   {'type_id': STORY_TYPES['cover'], 'title': 'Base Cover'})

    lists = _list_of_move(client, editor, _reserve(client, any_added_issue),
                          target)

    assert lists == ([], [])


@pytest.fixture
def series_with_brands(any_indexer, any_added_issue):
    """A series of three issues: all have the emblem of the first one, two
    also a second one."""
    issue = any_added_issue
    others = _issues(issue.series, '43', '44')
    second = Brand.objects.create(name='Second <Emblem>')
    for other in others:
        other.brand_emblem.set([issue.brand_emblem.get(), second])
    _add_history(any_indexer, *others)
    return issue.series


@pytest.mark.django_db
def test_series_move_names_the_removed_values(
        client, editor, publisher, any_added_issue, series_with_brands):
    """Before the move and for the approver: each name with its issues."""
    first = any_added_issue.brand_emblem.get().name
    indicia_publisher = any_added_issue.indicia_publisher.name
    revision = _reserve_series(client, series_with_brands)
    url = _series_move_url(revision, publisher)

    page = _get(client, url)
    client.post(url, {'comments': ''})
    compare = _compare(client, revision.changeset)

    for label, name, issues in (
      ('brand emblem', first, '3 issues'),
      ('brand emblem', 'Second <Emblem>', '2 issues'),
      ('indicia publisher', indicia_publisher, '1 issue')):
        assert escape('The %s "%s" will be removed from %s, as Target '
                      'Publisher does not have exactly one with this name.'
                      % (label, name, issues)) in page
        assert ('The %s "%s" is removed from %s.'
                % (label, escape(name), issues)) in compare
    assert not Brand.objects.filter(
      issue_revisions__changeset=revision.changeset).exists()


@pytest.mark.django_db
def test_series_move_does_not_name_what_is_kept(
        client, editor, publisher, any_added_issue, series_with_brands):
    """An emblem in use there, although it has a namesake there, and the
    only namesake of an indicia publisher are kept, the rest is named."""
    for emblem in (any_added_issue.brand_emblem.get(), Brand.objects.create(
                   name=any_added_issue.brand_emblem.get().name)):
        BrandUse.objects.create(publisher=publisher, emblem=emblem)
    namesake = IndiciaPublisher.objects.create(
      name=any_added_issue.indicia_publisher.name, parent=publisher,
      country=publisher.country)
    revision = _reserve_series(client, series_with_brands)
    url = _series_move_url(revision, publisher)

    page = _get(client, url)
    client.post(url, {'comments': ''})
    compare = _compare(client, revision.changeset)

    assert page.count('will be removed from') == 1
    assert compare.count('is removed from') == 1
    assert 'The brand emblem "Second &lt;Emblem&gt;" is removed' in compare
    moved = revision.changeset.issuerevisions.get(issue=any_added_issue)
    assert moved.indicia_publisher == namesake
    assert moved.brand_emblem.get() == any_added_issue.brand_emblem.get()


def _listed(page):
    """Return the names which the page of a series move lists as removed, as
    {(label, name): number of issues}."""
    return {(label, name): int(count) for label, name, count in re.findall(
      r'The (brand emblem|indicia publisher) "([^"]*)" (?:is|will be) '
      r'removed from (\d+) issue', html.unescape(page))}


def _publisher_values(issues):
    """Return what the issues or issue revisions have of their publisher."""
    return [(sorted(issue.brand_emblem.values_list('id', flat=True)),
             issue.indicia_publisher_id, issue.indicia_pub_not_printed)
            for issue in issues]


def _revisions(changeset):
    """Return the issue revisions of the change, in the order of the
    issues."""
    return changeset.issuerevisions.order_by('issue__sort_code')


@pytest.mark.django_db
def test_an_approved_series_move_keeps_its_list(
        client, editor, publisher, any_added_issue, series_with_brands):
    """The page of the move still names what it removed."""
    revision = _reserve_series(client, series_with_brands)
    _move_series(client, revision, publisher)
    removed = _listed(_compare(client, revision.changeset))
    assert removed['brand emblem', 'Second <Emblem>'] == 2

    _approve(revision.changeset, editor)

    assert _listed(_compare(client, revision.changeset)) == removed


@pytest.mark.django_db
def test_a_discarded_series_move_has_no_list(
        client, editor, publisher, any_added_issue, series_with_brands):
    """It removed nothing."""
    revision = _reserve_series(client, series_with_brands)
    _move_series(client, revision, publisher)
    assert _listed(_compare(client, revision.changeset))

    _close(client, revision.changeset, editor, 'discarded')
    page = _compare(client, revision.changeset)

    assert 'Series moved from' in page
    assert _listed(page) == {}


@pytest.mark.django_db
def test_series_moved_back_gets_everything_back(
        client, editor, publisher, any_added_issue, series_with_brands):
    """A second move, to the own publisher of the series, removes nothing,
    also not the second emblem, of which no use is recorded there. That no
    indicia publisher is printed stays through both moves."""
    any_added_issue.indicia_pub_not_printed = True
    any_added_issue.save()
    own = series_with_brands.publisher
    issues = series_with_brands.active_issues().order_by('sort_code')
    before = _publisher_values(issues)
    revision = _reserve_series(client, series_with_brands)
    _move_series(client, revision, publisher)
    assert _publisher_values(_revisions(revision.changeset)) == [
      ([], None, True), ([], None, False), ([], None, False)]
    _retract(client, revision.changeset)

    assert _listed(_get(client, _series_move_url(revision, own))) == {}
    _move_series(client, revision, own)

    assert _publisher_values(_revisions(revision.changeset)) == before
    assert _listed(_compare(client, revision.changeset)) == {}
    _approve(revision.changeset, editor)
    assert _publisher_values(issues.all()) == before


@pytest.mark.django_db
def test_second_move_of_the_series_starts_from_its_issues(
        client, editor, publisher, any_country, any_added_issue,
        series_with_brands):
    """The third publisher uses the first emblem, the second one did not:
    the emblem is back, and only the rest is named and removed."""
    first = any_added_issue.brand_emblem.get()
    third = Publisher.objects.create(name='Third Publisher', year_began=1950,
                                     country=any_country)
    BrandUse.objects.create(publisher=third, emblem=first)
    revision = _reserve_series(client, series_with_brands)
    _move_series(client, revision, publisher)
    _retract(client, revision.changeset)

    page = _get(client, _series_move_url(revision, third))
    _move_series(client, revision, third)

    removed = {
      ('brand emblem', 'Second <Emblem>'): 2,
      ('indicia publisher', any_added_issue.indicia_publisher.name): 1}
    assert _listed(page) == removed
    assert _listed(_compare(client, revision.changeset)) == removed
    _approve(revision.changeset, editor)
    issues = series_with_brands.active_issues()
    assert _publisher_values(issues) == [([first.id], None, False)] * 3


@pytest.mark.django_db
def test_the_approver_sees_a_loss_at_the_own_publisher(
        client, editor, publisher, any_added_issue, series_with_brands):
    """A change which was sent back to the own publisher of the series, but
    whose issues did not get their values back, says so."""
    own = series_with_brands.publisher
    revision = _reserve_series(client, series_with_brands)
    _move_series(client, revision, publisher)
    revision.publisher = own
    revision.save()

    page = _compare(client, revision.changeset)

    assert 'Series moved from' not in page
    assert _listed(page) == {
      ('brand emblem', any_added_issue.brand_emblem.get().name): 3,
      ('brand emblem', 'Second <Emblem>'): 2,
      ('indicia publisher', any_added_issue.indicia_publisher.name): 1}


@pytest.mark.django_db
def test_two_emblems_become_the_same_one(client, editor, publisher,
                                         any_added_issue):
    """The issue has the only namesake at the new publisher once."""
    any_added_issue.brand_emblem.set(
      [Brand.objects.create(name='Twin Emblem') for _number in range(2)])
    namesake = Brand.objects.create(name='Twin Emblem')
    BrandUse.objects.create(publisher=publisher, emblem=namesake)
    revision = _reserve_series(client, any_added_issue.series)

    _move_series(client, revision, publisher)

    moved = revision.changeset.issuerevisions.get()
    assert list(moved.brand_emblem.all()) == [namesake]


@pytest.mark.django_db
def test_an_issue_with_two_emblems_of_one_name_counts_once(
        client, editor, publisher, any_added_issue):
    """Both are removed, and the name is listed once with one issue."""
    twins = [Brand.objects.create(name='Twin Emblem') for _number in range(2)]
    any_added_issue.brand_emblem.set(twins)
    any_added_issue.revisions.get().brand_emblem.set(twins)
    revision = _reserve_series(client, any_added_issue.series)

    page = _get(client, _series_move_url(revision, publisher))
    _move_series(client, revision, publisher)
    compare = _compare(client, revision.changeset)

    for text in (page, compare):
        assert _listed(text)['brand emblem', 'Twin Emblem'] == 1
        assert html.unescape(text).count('"Twin Emblem"') == 1


@pytest.mark.django_db
def test_a_deleted_issue_is_not_counted(
        client, editor, publisher, any_added_issue, series_with_brands):
    """It is not moved, so both pages count only the other issues."""
    first = any_added_issue.brand_emblem.get()
    deleted, = _issues(series_with_brands, '45')
    deleted.brand_emblem.set([first])
    deleted.indicia_publisher = any_added_issue.indicia_publisher
    deleted.deleted = True
    deleted.save()
    revision = _reserve_series(client, series_with_brands)

    page = _get(client, _series_move_url(revision, publisher))
    _move_series(client, revision, publisher)

    removed = {
      ('brand emblem', first.name): 3,
      ('brand emblem', 'Second <Emblem>'): 2,
      ('indicia publisher', any_added_issue.indicia_publisher.name): 1}
    assert _listed(page) == removed
    assert _listed(_compare(client, revision.changeset)) == removed


@pytest.mark.django_db
def test_queries_do_not_grow_with_the_issues(
        client, editor, publisher, any_added_issue, series_with_brands):
    """The page of a long series asks as much as that of a short one."""
    revision = _reserve_series(client, series_with_brands)
    url = _series_move_url(revision, publisher)
    _get(client, url)
    with CaptureQueriesContext(connection) as before:
        _get(client, url)
    for issue in _issues(series_with_brands, *map(str, range(50, 70))):
        issue.brand_emblem.set([Brand.objects.create(name=issue.number)])

    with CaptureQueriesContext(connection) as after:
        page = _get(client, url)

    assert 'The brand emblem &quot;69&quot; will be removed' in page
    assert len(after) == len(before)


@pytest.mark.django_db
def test_the_move_asks_as_much_for_many_issues(
        client, editor, publisher, any_added_issue, series_with_brands,
        monkeypatch):
    """To give the values to the issues, once these are in the change. The
    submit, which goes over the issues one by one, is left out."""
    for issue in _issues(series_with_brands, *map(str, range(50, 70))):
        issue.brand_emblem.set([Brand.objects.create(name=issue.number)])
        issue.indicia_publisher = IndiciaPublisher.objects.create(
          name=issue.number, parent=series_with_brands.publisher,
          country=publisher.country)
        issue.save()
        _add_history(editor, issue)
    revision = _reserve_series(client, series_with_brands)
    _move_series(client, revision, publisher)
    _retract(client, revision.changeset)
    monkeypatch.setattr('apps.oi.views.submit',
                        lambda request, id: HttpResponse())
    url = _series_move_url(revision, series_with_brands.publisher)

    queries = []
    for count in (23, 3):
        for left_out in _revisions(revision.changeset)[count:]:
            left_out.delete()
        with CaptureQueriesContext(connection) as asked:
            client.post(url, {'comments': ''})
        revisions = _revisions(revision.changeset)
        assert len(revisions) == count
        assert all(one.brand_emblem.exists() for one in revisions)
        assert all(one.indicia_publisher for one in revisions[3:])
        queries.append(len(asked))

    assert queries[0] == queries[1]


# the place in the new series -------------------------------------------------

@pytest.mark.django_db
@pytest.mark.parametrize('place', [0, 1, 2, None])
def test_moved_issue_gets_the_chosen_place(client, editor, any_added_issue,
                                           place):
    """After any issue of the new series, or first."""
    target = _series(any_added_issue.series)
    issues = _issues(target, '1', '2', '3')
    revision = _reserve(client, any_added_issue)

    _move(client, revision, target,
          None if place is None else issues[place])
    _approve(revision.changeset, editor)

    issues.insert(0 if place is None else place + 1, any_added_issue)
    assert _order(target) == _ids(*issues)


@pytest.mark.django_db
def test_the_last_issue_is_proposed(client, editor, any_added_issue):
    """As in the form which adds an issue; first in an empty series."""
    target = _series(any_added_issue.series)
    revision = _reserve(client, any_added_issue)
    assert _proposed_place(_get(client, _move_url(revision, target))) == ''

    issues = _issues(target, '1', '2')

    page = _get(client, _move_url(revision, target))
    assert _proposed_place(page) == str(issues[-1].id)
    assert '[add as first issue]' in page


@pytest.mark.django_db
def test_a_variant_is_proposed_after_its_base(client, editor,
                                              any_added_variant):
    """After the last variant of the base, if the base is in the series."""
    base = any_added_variant.variant_of
    target = _series(base.series)
    revision = _reserve(client, any_added_variant)
    first, last = _issues(target, '1', '2')
    page = _get(client, _move_url(revision, target))
    assert _proposed_place(page) == str(last.id)

    Issue.objects.filter(id=base.id).update(series=target, sort_code=9)
    other = Issue.objects.create(series=target, number='42', sort_code=10,
                                 variant_of=base, variant_name='other')
    Issue.objects.create(series=target, number='99', sort_code=11)

    page = _get(client, _move_url(revision, target))
    assert _proposed_place(page) == str(other.id)


@pytest.mark.django_db
def test_a_variant_is_proposed_after_a_base_without_other_variants(
        client, editor, any_added_variant):
    """After the base itself, not after the last issue of the series."""
    base = any_added_variant.variant_of
    target = _series(base.series)
    revision = _reserve(client, any_added_variant)
    Issue.objects.filter(id=base.id).update(series=target, sort_code=0)
    Issue.objects.create(series=target, number='99', sort_code=1)

    page = _get(client, _move_url(revision, target))

    assert _proposed_place(page) == str(base.id)


@pytest.mark.django_db
def test_a_place_of_another_series_is_refused(client, editor,
                                              any_added_issue):
    """The page comes back with the error and the issue is not moved."""
    target = _series(any_added_issue.series)
    _issues(target, '1')
    revision = _reserve(client, any_added_issue)

    response = client.post(_move_url(revision, target),
                           {'after': any_added_issue.id})

    assert response.status_code == 200
    page = response.content.decode()
    assert 'Select a valid choice.' in page
    assert 'Confirm move of issue' in page
    revision.refresh_from_db()
    assert revision.series == any_added_issue.series
    assert revision.after is None


@pytest.mark.django_db
def test_cancel_moves_nothing(client, editor, any_added_issue):
    """Cancel leaves the page, whatever the field of the place holds."""
    target = _series(any_added_issue.series)
    revision = _reserve(client, any_added_issue)

    response = client.post(_move_url(revision, target),
                           {'cancel': 'Cancel', 'after': '0'})

    assert response.status_code == 302
    assert response.url == reverse('edit',
                                   kwargs={'id': revision.changeset.id})
    revision.refresh_from_db()
    assert revision.series == any_added_issue.series


@pytest.mark.django_db
def test_an_issue_moved_back_keeps_its_place(client, editor,
                                             any_added_issue):
    """Back in its own series there is no place to ask or to keep."""
    own = any_added_issue.series
    _issues(own, '43', '44')
    order = _order(own)
    target = _series(own)
    other, = _issues(target, '1')
    revision = _reserve(client, any_added_issue)
    _move(client, revision, target, other)

    url = _move_url(revision, own)
    assert 'name="after"' not in _get(client, url)
    client.post(url, {'comments': ''})

    revision.refresh_from_db()
    assert revision.series == own
    assert revision.after is None
    _approve(revision.changeset, editor)
    assert _order(own) == order


@pytest.mark.django_db
def test_two_issues_moved_after_the_same_issue(client, editor,
                                               any_added_issue):
    """Both are placed, in the order in which they were reserved."""
    second, = _issues(any_added_issue.series, '43')
    _add_history(editor, second)
    target = _series(any_added_issue.series)
    one, two = _issues(target, '1', '2')
    revisions = _reserve_two(client, second, any_added_issue)
    for revision in revisions:
        _move(client, revision, target, one)

    _approve(revisions[0].changeset, editor)

    assert _order(target) == _ids(one, any_added_issue, second, two)


@pytest.mark.django_db
@pytest.mark.parametrize('first_goes_first', [True, False])
def test_two_issues_moved_to_different_places(
        client, editor, any_added_issue, first_goes_first):
    """The place of the one does not disturb that of the other."""
    second, = _issues(any_added_issue.series, '43')
    _add_history(editor, second)
    target = _series(any_added_issue.series)
    one, two, three = _issues(target, '1', '2', '3')
    pair = [any_added_issue, second]
    revisions = _reserve_two(client, *pair)
    first, last = (0, 1) if first_goes_first else (1, 0)
    _move(client, revisions[last], target, two)
    _move(client, revisions[first], target, None)

    _approve(revisions[0].changeset, editor)

    assert _order(target) == _ids(pair[first], one, two, pair[last], three)


@pytest.mark.django_db
@pytest.mark.parametrize('moved_first', [True, False])
def test_an_issue_goes_after_the_other_one_of_the_change(
        client, editor, any_added_issue, moved_first):
    """The other issue is in the new series already and is not moved: the
    approval places the moved one after it."""
    target = _series(any_added_issue.series)
    one, two, three = _issues(target, '1', '2', '3')
    _add_history(editor, two)
    pair = [any_added_issue, two]
    revisions = _reserve_two(client, *(pair if moved_first else pair[::-1]))
    revision = revisions[0 if moved_first else 1]
    _move(client, revision, target, two)

    _approve(revision.changeset, editor)

    assert _order(target) == _ids(one, two, any_added_issue, three)


@pytest.mark.django_db
@pytest.mark.parametrize('moved_first', [True, False])
def test_first_stays_first_next_to_an_issue_of_the_new_series(
        client, editor, any_added_issue, moved_first):
    """The other issue of the change, which is in the new series already,
    does not place the moved one."""
    target = _series(any_added_issue.series)
    one, two = _issues(target, '1', '2')
    _add_history(editor, two)
    pair = [any_added_issue, two]
    revisions = _reserve_two(client, *(pair if moved_first else pair[::-1]))
    revision = revisions[0 if moved_first else 1]
    _move(client, revision, target, None)

    _approve(revision.changeset, editor)

    assert _order(target) == _ids(any_added_issue, one, two)


@pytest.fixture
def new_variant(client, editor, any_added_issue):
    """The revision of a variant added to the change of its base, whose
    revision is made first."""
    changeset = _reserve(client, any_added_issue).changeset
    revision = IssueRevision.objects.create(
      changeset=changeset, series=any_added_issue.series,
      variant_of=any_added_issue, after=any_added_issue,
      variant_name='Shiny', number=any_added_issue.number,
      indicia_publisher=any_added_issue.indicia_publisher,
      no_title=True, no_volume=True, no_isbn=True, no_rating=True,
      no_barcode=True, no_brand=True, no_indicia_frequency=True,
      publication_date='February 1947', key_date='1947-02-00', page_count=32)
    changeset.change_type = CTYPES['variant_add']
    changeset.save()
    return revision


@pytest.mark.django_db
def test_base_and_new_variant_move_together(client, editor, new_variant,
                                            any_added_issue):
    """After the same issue: the base first, then its variant."""
    target = _series(any_added_issue.series)
    one, two = _issues(target, '1', '2')
    base = new_variant.changeset.issuerevisions.get(issue=any_added_issue)
    _move(client, base, target, one)
    _move(client, new_variant, target, one)

    _approve(base.changeset, editor)

    new_variant.refresh_from_db()
    assert _order(target) == _ids(one, any_added_issue, new_variant.issue,
                                  two)


@pytest.mark.django_db
def test_edit_form_of_a_moved_variant_keeps_the_place(
        client, new_variant, any_added_issue):
    """The form offers the issues of the new series, the chosen one set."""
    target = _series(any_added_issue.series)
    one, two = _issues(target, '1', '2')
    _move(client, new_variant, target, one)

    page = _get(client, reverse('edit_revision',
                                kwargs={'model_name': 'issue',
                                        'id': new_variant.id}))

    assert _proposed_place(page) == str(one.id)
    assert '<option value="%d">' % two.id in page
    assert '[add as first issue]' in page


@pytest.mark.django_db
def test_edit_form_of_a_variant_not_moved_offers_the_base(
        client, new_variant, any_added_issue):
    """Only the base and its variants, as before."""
    other, = _issues(any_added_issue.series, '43')

    page = _get(client, reverse('edit_revision',
                                kwargs={'model_name': 'issue',
                                        'id': new_variant.id}))

    assert _proposed_place(page) == str(any_added_issue.id)
    assert '<option value="%d">' % other.id not in page
    assert '[add as first issue]' not in page


# what the approver and the preview show --------------------------------------

def _place_row(page):
    """Return the row of the place in the table of the compare page."""
    return re.search(r'<tr[^>]*>\s*<td[^>]*> Add Issue After </td>.*?</tr>',
                     page, re.S)


@pytest.mark.django_db
def test_the_approver_sees_the_place(client, editor, any_added_issue):
    """The chosen issue, or that the issue becomes the first one."""
    target = _series(any_added_issue.series)
    one, two = _issues(target, '1', '2')
    revision = _reserve(client, any_added_issue)
    assert not _place_row(_compare(client, revision.changeset))

    _move(client, revision, target, one)
    row = _place_row(_compare(client, revision.changeset))
    assert row and str(one) in row[0]
    assert 'None' not in row[0]

    _move(client, revision, target, None)
    row = _place_row(_compare(client, revision.changeset))
    assert row and '[add as first issue]' in row[0]


@pytest.mark.django_db
@pytest.mark.parametrize('place, neighbours', [
    (0, (0, 1)), (1, (1, 2)), (2, (2, None)), (None, (None, 0))])
def test_preview_shows_the_neighbours_at_the_new_place(
        client, editor, any_added_issue, place, neighbours):
    """Not the issues at its old number in the new series."""
    target = _series(any_added_issue.series)
    issues = _issues(target, '1', '2', '3')
    revision = _reserve(client, any_added_issue)
    _move(client, revision, target,
          None if place is None else issues[place])

    response = client.get(reverse(
      'preview_revision', kwargs={'model_name': 'issue',
                                  'id': revision.id}))

    assert response.status_code == 200
    assert [response.context['prev_issue'], response.context['next_issue']] \
        == [None if n is None else issues[n] for n in neighbours]


@pytest.mark.django_db
def test_preview_of_a_moved_variant_skips_the_base(client, editor,
                                                   any_added_variant):
    """The neighbours are those of the base, and base issues themselves."""
    base = any_added_variant.variant_of
    target = _series(base.series)
    before, = _issues(target, '41')
    Issue.objects.filter(id=base.id).update(series=target, sort_code=1)
    after = Issue.objects.create(series=target, number='43', sort_code=4)
    for number, issue, sort_code in (('42', base, 2), ('43', after, 3)):
        Issue.objects.create(series=target, number=number, variant_of=issue,
                             variant_name='other', sort_code=sort_code)
    revision = _reserve(client, any_added_variant)
    _move(client, revision, target, base)

    response = client.get(reverse(
      'preview_revision', kwargs={'model_name': 'issue',
                                  'id': revision.id}))

    assert response.status_code == 200
    assert response.context['prev_issue'] == before
    assert response.context['next_issue'] == after


# the chosen issue leaves the new series first -------------------------------

def _leave(client, editor, issue):
    """Move the issue to one more series by a change approved at once."""
    _add_history(editor, issue)
    revision = _reserve(client, issue)
    _move(client, revision, _series(issue.series), None)
    _approve(revision.changeset, editor)


def _shown_place(client, revision):
    """Return the row of the place on the compare page of the change."""
    row = _place_row(_compare(client, revision.changeset))
    assert row
    return row[0]


@pytest.mark.django_db
def test_the_place_stays_when_its_issue_leaves(client, editor,
                                               any_added_issue):
    """The issue goes after the one which was before the chosen one."""
    target = _series(any_added_issue.series)
    one, two, three, four = _issues(target, '1', '2', '3', '4')
    revision = _reserve(client, any_added_issue)
    _move(client, revision, target, three)

    _leave(client, editor, three)

    shown = _shown_place(client, revision)
    assert str(two) in shown and str(three) not in shown
    preview = client.get(reverse(
      'preview_revision', kwargs={'model_name': 'issue',
                                  'id': revision.id})).context
    assert [preview['prev_issue'], preview['next_issue']] == [two, four]
    _approve(revision.changeset, editor)
    assert _order(target) == _ids(one, two, any_added_issue, four)


@pytest.mark.django_db
def test_the_place_after_the_first_issue_becomes_the_first(
        client, editor, any_added_issue):
    """No issue is before the chosen one, and the approver sees it."""
    target = _series(any_added_issue.series)
    one, two = _issues(target, '1', '2')
    revision = _reserve(client, any_added_issue)
    _move(client, revision, target, one)

    _leave(client, editor, one)

    assert '[add as first issue]' in _shown_place(client, revision)
    _approve(revision.changeset, editor)
    assert _order(target) == _ids(any_added_issue, two)


@pytest.mark.django_db
def test_the_place_is_after_an_issue_which_is_not_deleted(
        client, editor, any_added_issue):
    """A deleted issue before the chosen one is passed over."""
    target = _series(any_added_issue.series)
    one, two, three, four = _issues(target, '1', '2', '3', '4')
    two.deleted = True
    two.save()
    revision = _reserve(client, any_added_issue)
    _move(client, revision, target, three)

    _leave(client, editor, three)

    assert str(one) in _shown_place(client, revision)
    _approve(revision.changeset, editor)
    assert _order(target) == _ids(one, any_added_issue, four)


@pytest.mark.django_db
@pytest.mark.parametrize('own_goes_first', [True, False])
def test_two_issues_trade_their_places(client, editor, any_added_issue,
                                       own_goes_first):
    """Each issue of the change is placed after the other one, so each
    place leaves its series during the approval."""
    own = any_added_issue.series
    middle, last = _issues(own, '43', '44')
    target = _series(own)
    one, two, three = _issues(target, '1', '2', '3')
    _add_history(editor, middle, two)
    pair = [middle, two] if own_goes_first else [two, middle]
    revisions = _reserve_two(client, *pair)
    for revision, other in zip(revisions, pair[::-1]):
        _move(client, revision, other.series, other)

    _approve(revisions[0].changeset, editor)

    assert _order(own) == _ids(any_added_issue, two, last)
    assert _order(target) == _ids(one, middle, three)


@pytest.mark.django_db
def test_an_added_issue_keeps_its_place(client, editor, any_added_issue):
    """The form which adds an issue asks for the same place."""
    CreditType.objects.get_or_create(
      id=CREDIT_TYPES['editing'],
      defaults={'name': 'editing', 'sort_code': CREDIT_TYPES['editing']})
    own = any_added_issue.series
    middle, last = _issues(own, '43', '44')
    url = reverse('add_issue', kwargs={'series_id': own.id})
    page = client.get(url)
    data = QueryDict(mutable=True)
    _add_form_data(data, page.context['form'])
    for name in ('credits_formset', 'code_number_formset',
                 'external_link_formset'):
        if page.context.get(name) is not None:
            _add_formset_data(data, page.context[name])
    data['number'] = '43a'
    data['after'] = middle.id
    client.post(url, data)
    revision = IssueRevision.objects.get(number='43a')
    assert revision.after == middle

    _leave(client, editor, middle)

    assert str(any_added_issue) in _shown_place(client, revision)
    _approve(revision.changeset, editor)
    revision.refresh_from_db()
    assert _order(own) == _ids(any_added_issue, revision.issue, last)


@pytest.mark.django_db
def test_only_the_open_places_in_the_left_series_change(
        client, editor, any_added_issue):
    """A revision placed after the issue in another series, and one which is
    committed or discarded, keep what they say."""
    target = _series(any_added_issue.series)
    _one, two = _issues(target, '1', '2')
    changeset = Changeset.objects.create(
      indexer=editor, state=states.OPEN, change_type=CTYPES['issue_add'])
    kept = [IssueRevision.objects.create(
              changeset=changeset, series=series, number='9', after=two,
              committed=committed)
            for series, committed in ((any_added_issue.series, None),
                                      (target, True), (target, False))]

    _leave(client, editor, two)

    for revision in kept:
        revision.refresh_from_db()
        assert revision.after == two
