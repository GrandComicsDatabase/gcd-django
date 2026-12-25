"""Guards of the editing pages around an "also known as" record.

Sources: issue #1179 ("Editing: on the indexed issue, 'Add Also Known As
Issue In Series With ID', next to 'Move To Series With ID'"; "the change
goes through the editing queue like any issue change"; "These records
are not variant issues"; "Its other fields stay empty: cover, sequences
and issue data are shown from the indexed issue"; "an 'Also Known As'
column, hidden when empty"), ballot 179 ("the issue display would note
that the issue is known under two names",
https://www.comics.org/voting/ballot/179/), and the maintainer's review
rule on deleted rows ("deleted revisions should be filtered out",
https://github.com/GrandComicsDatabase/gcd-django/pull/1147).

These pages already behave as the sources say; the tests keep them so.
Every page is reached from a rendered page and every form is posted as
the page renders it, with the helpers of test_also_known_as_change_pages
and test_also_known_as_editing.
"""

from types import SimpleNamespace

import pytest
from django.contrib.auth.models import Permission, User
from django.db.models import Max
from django.urls import reverse

from apps.gcd.models import Cover, Issue, Series
from apps.gcd.tests.test_also_known_as_details_of_base import _details_of
from apps.gcd.tests.test_also_known_as_pages import _read
from apps.indexer.models import Indexer
from apps.oi import states
from apps.oi.models import (
    Changeset, CTYPES, IssueRevision, SeriesRevision)
from apps.oi.tests.test_also_known_as_change_pages import (
    _add_record, _add_variant, _base_revision, _compare, _page_reserve,
    _published, _text, catalog, indexer)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _edit_page, _forms, _record_form, _series)
from apps.oi.tests.test_also_known_as_record_editing import _delete_record
from apps.oi.tests.test_also_known_as_review_pages import (
    _approved_record, _form_to)

# the fixtures of the shared file, which pytest finds by these names
__all__ = ['catalog', 'indexer']

ALSO_KNOWN_AS = 2
ADD_BUTTON = 'Add Also Known As Issue In Series With ID'
MOVE_BUTTON = 'Move To Series With ID'
MOVE_COVERS = 'Move Covers Between Both Issues'
COLUMN = 'Also Known As'
SECOND_NAME = 'Second Series (Test Publisher, 1995 series)'


def _preview_url(model_name, revision_id):
    """Return the address of the "Preview" of a revision."""
    return reverse('preview_revision',
                   kwargs={'model_name': model_name, 'id': revision_id})


def _clicked_preview(client, changeset, revision_id):
    """Click the "Preview" link of an issue revision on the changeset
    page; return the preview response."""
    url = _preview_url('issue', revision_id)
    links = [href for href, _ in _read(_edit_page(client, changeset)).links
             if href == url]
    assert links, 'no Preview link of the revision on the changeset page'
    return client.get(links[0])


def _approved_variant(indexer, base, name):
    """Return an ordinary variant of `base` in its series, named `name`,
    added by an approved change."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.OPEN,
        change_type=CTYPES['variant_add'])
    revision = IssueRevision.objects.create(
        changeset=changeset, series=base.series, number=base.number,
        variant_of=base, variant_name=name)
    revision.commit_to_display()
    changeset.state = states.APPROVED
    changeset.save()
    return Issue.objects.get(id=revision.issue.id)


# T2: the preview of an issue has no "Also known as" line


@pytest.mark.django_db
def test_preview_has_no_also_known_as_line(client, indexer, catalog):
    """The preview of an indexed issue under edit has no "Also known
    as" line.

    The preview shows the revision being previewed, not the published
    header: the third header line of #1179 ("Also known as <series>
    #<number>") is a line of the issue page, not of the preview.
    """
    changeset = _page_reserve(client, catalog.known)

    text = _text(_clicked_preview(
        client, changeset, _base_revision(changeset, catalog.known).id))

    assert 'Test Series' in text
    assert 'Also known as' not in text


# T3: "Move Covers Between Both Issues" on the changeset page


@pytest.mark.django_db
@pytest.mark.parametrize('added, offered', (('record', False),
                                            ('variant', True)))
def test_changeset_page_offers_no_cover_move_for_a_record(
        client, indexer, catalog, added, offered):
    """A change that adds a record to an issue with a cover has no
    "Move Covers Between Both Issues"; a change that adds a variant has
    it.

    #1179: the record's "other fields stay empty: cover, sequences and
    issue data are shown from the indexed issue", so it has no cover to
    move; a new variant can take a cover of its base, as on beta.
    """
    Cover.objects.create(issue=catalog.base)
    changeset = _page_reserve(client, catalog.base)
    if added == 'record':
        changeset = _add_record(client, changeset, catalog.second,
                                catalog.numbers['13'], '33')
        assert changeset.issuerevisions.filter(
            relation_type=ALSO_KNOWN_AS).exists()
    else:
        changeset = _add_variant(client, changeset, catalog.base)

    buttons = [value for form in _forms(_edit_page(client, changeset))
               for _, value in form['submits']]

    assert (MOVE_COVERS in buttons) is offered


# T4: the series id of "Move To Series With ID" and of the add button


def _button(client, changeset, label):
    """Return the form of the changeset page whose button is `label`."""
    form = next((form for form in _forms(_edit_page(client, changeset))
                 if any(value == label for _, value in form['submits'])),
                None)
    assert form is not None, 'no %r on the changeset page' % label
    assert form['method'] == 'get'
    return form


def _singleton(catalog):
    """Return a new singleton series of the publisher of Test Series."""
    series = Series.objects.create(
        name='Single Book', sort_name='Single Book', year_began=2010,
        publisher=catalog.base_series.publisher,
        country=catalog.base_series.country,
        language=catalog.base_series.language, is_singleton=True,
        is_comics_publication=True, issue_count=1)
    Issue.objects.create(series=series, number='[nn]', sort_code=1)
    return series


@pytest.mark.django_db
@pytest.mark.parametrize('label, singleton_error', (
    (MOVE_BUTTON, 'Issues cannot be moved into a singleton series.'),
    (ADD_BUTTON, 'Issues cannot be added to a singleton series.')))
@pytest.mark.parametrize('case', ('not_a_number', 'no_such_series',
                                  'no_field', 'singleton'))
def test_series_id_errors_of_move_and_add(client, indexer, catalog,
                                          label, singleton_error, case):
    """Both buttons answer a wrong series id with beta's messages and
    change nothing.

    #1179: the add button is "next to 'Move To Series With ID'" and
    takes the series id in the same form, so it gives the answers of
    Move To Series With ID: "Series id must be an integer number.",
    "No series with id N.", "No series id given." and the singleton
    refusal. No revision is added and the issue stays in its series.
    """
    changeset = _page_reserve(client, catalog.plain)
    revisions = set(changeset.issuerevisions.values_list('id', flat=True))
    form = _button(client, changeset, label)
    button = next(s for s in form['submits'] if s[1] == label)
    no_id = 1000 + Series.objects.aggregate(top=Max('id'))['top']
    if case == 'not_a_number':
        values, expected = {'series_id': 'abc'}, \
            'Series id must be an integer number.'
    elif case == 'no_such_series':
        values, expected = {'series_id': no_id}, \
            'No series with id %d.' % no_id
    elif case == 'singleton':
        values, expected = {'series_id': _singleton(catalog).id}, \
            singleton_error
    else:
        values, expected = {}, 'No series id given.'
    data = _data(form, submit=button, **values)
    if case == 'no_field':
        data.pop('series_id', None)

    response = client.get(form['action'], data)

    assert expected in _text(response)
    assert _record_form(response) is None
    assert set(changeset.issuerevisions.values_list(
        'id', flat=True)) == revisions
    assert _base_revision(changeset, catalog.plain).series_id == \
        catalog.base_series.id


# T5: only the reservation holder adds a record


@pytest.mark.django_db
def test_only_the_reservation_holder_adds_a_record(client, indexer,
                                                   catalog, any_country):
    """A second indexer cannot add a record to the first indexer's
    reserved issue, neither by the add address nor by posting its form.

    #1179: "the change goes through the editing queue like any issue
    change"; as with Move To Series With ID ("Only the reservation
    holder may move issues."), the answer is "Only the reservation
    holder may add issue names.", and no record revision is added.
    """
    changeset = _page_reserve(client, catalog.plain)
    form = _button(client, changeset, ADD_BUTTON)
    button = next(s for s in form['submits'] if s[1] == ADD_BUTTON)
    get_data = _data(form, submit=button, series_id=catalog.second.id)
    record_form = _record_form(client.get(form['action'], get_data))
    assert record_form is not None, 'the holder gets no record form'
    submit = next(s for s in record_form['submits']
                  if not (s[0] or '').startswith('cancel'))
    post_data = _data(record_form, submit=submit,
                      after=catalog.numbers['13'].id, number='33')
    other = User.objects.create_user('other_indexer')
    Indexer.objects.create(user=other, country=any_country,
                           max_reservations=10)
    other.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    client.force_login(other)

    answers = [client.get(form['action'], get_data, follow=True),
               client.post(record_form['action'], post_data, follow=True)]

    for response in answers:
        assert 'Only the reservation holder may add issue names.' in \
            _text(response)
    assert not IssueRevision.objects.filter(
        relation_type=ALSO_KNOWN_AS, changeset=changeset).exists()


# T6: "Preview changes" on the compare page of other types


def _reserved_publisher(client, publisher):
    """Click Edit on the publisher page; return the open changeset."""
    url = reverse('reserve_revision',
                  kwargs={'model_name': 'publisher', 'id': publisher.id})
    form = _form_to(client.get(publisher.get_absolute_url()), url)
    assert form is not None, 'no Edit on the publisher page'
    assert client.post(url, _data(form)).status_code == 302
    return Changeset.objects.get(state=states.OPEN,
                                 publisherrevisions__publisher=publisher)


@pytest.mark.django_db
def test_compare_of_other_types_keeps_preview_changes(client, indexer,
                                                      any_added_publisher):
    """The compare page of a pending publisher change links its preview
    under "Preview changes".

    On beta the compare page links "Preview changes" for every pending
    revision that is not a deletion; the record's own compare has none
    (#1179: "the page of the record leads to the page of the indexed
    issue"), and the other types keep theirs.
    """
    changeset = _reserved_publisher(client, any_added_publisher)
    changeset.submit(notes='')
    revision = changeset.publisherrevisions.get()

    page = _compare(client, changeset)

    assert 'Preview changes' in _text(page)
    assert _preview_url('publisher', revision.id) in [
        href for href, _ in _read(page).links]


# T7 and T8: variants in the preview


@pytest.mark.django_db
def test_preview_of_a_new_variant_lists_no_record(client, indexer,
                                                  catalog, any_indexer):
    """The preview of a variant being added to an issue with a record
    lists the issue's variants, not its record.

    #1179: "These records are not variant issues: no '[unnamed
    variant]', no 'This issue has 1 variant', not counted among the
    variant issues". Test Series #3 has the ordinary variant "Cover A"
    and the record Second Series #34; the preview of the new variant
    "Cover B" lists Cover A and names neither Second Series nor 34.
    """
    _approved_variant(any_indexer, catalog.known, 'Cover A')
    changeset = _page_reserve(client, catalog.known)
    changeset = _add_variant(client, changeset, catalog.known)
    variant = changeset.issuerevisions.get(issue=None)

    response = _clicked_preview(client, changeset, variant.id)
    text = _text(response)

    assert 'Cover A' in text
    assert 'Second Series' not in text
    assert catalog.record.get_absolute_url() not in [
        href for href, _ in _read(response).links]


@pytest.mark.django_db
def test_preview_of_a_base_lists_its_new_variant(client, indexer,
                                                 catalog):
    """The preview of an issue in a change that adds a variant to it
    lists the new variant.

    On beta the preview of a base adds the variants of the same change
    to its list of variants; #1179 leaves variants as they are ("These
    records are not variant issues"). Test Series #2 has no record and
    no variant; the change adds the variant "Cover B", so its preview
    says "This issue has 1 variant".
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_variant(client, changeset, catalog.plain)

    text = _text(_clicked_preview(
        client, changeset, _base_revision(changeset, catalog.plain).id))

    assert 'This issue has 1 variant' in text


# T10: a deleted record is not named in Details by Issue


@pytest.mark.django_db
def test_deleted_record_is_not_named_in_details(client, indexer, catalog,
                                                any_indexer):
    """A record deleted through the queue leaves Details by Issue of
    the indexed issue's series; with the last one the column goes.

    Test Series #3 is known as Second Series #34 and #4 as Second Series
    #36. The record of #3 is deleted from the page of #3 (its Delete,
    confirmed and approved): the row of #3 names no record, the row of
    #4 still names #36. Then the record of #4 is deleted the same way:
    Test Series has no "Also Known As" column. Sources: #1179 "an 'Also
    Known As' column, hidden when empty"; "deleted revisions should be
    filtered out" and "filter for deleted=False in all relevant places"
    (maintainer's reviews of #1147 and #1112).
    """
    fourth = _published(any_indexer, catalog.base_series, number='4')
    fourth_record = _approved_record(any_indexer, fourth, catalog.second,
                                     '36', catalog.numbers['35'])
    _delete_record(client, indexer, SimpleNamespace(base=catalog.known,
                                                    record=catalog.record))

    rows = {row['Issue'][0]: row
            for row in _details_of(client, catalog.base_series)}

    assert rows['4'][COLUMN][0] == '%s #36' % SECOND_NAME
    text, links = rows['3'][COLUMN]
    assert 'Second Series' not in text and '#34' not in text
    assert links == []

    _delete_record(client, indexer, SimpleNamespace(base=fourth,
                                                    record=fourth_record))

    rows = _details_of(client, catalog.base_series)

    assert all(COLUMN not in row for row in rows)


# T11: no record in a series that is pending deletion


def _queue_deletion(indexer, series):
    """Queue the deletion of `series`, as Delete on its page does: a
    pending change with a series revision that deletes the series."""
    changeset = Changeset.objects.create(
        indexer=indexer, state=states.PENDING, change_type=CTYPES['series'])
    SeriesRevision.objects.create(
        changeset=changeset, series=series, deleted=True, name=series.name,
        leading_article=False, publisher=series.publisher,
        country=series.country, language=series.language,
        year_began=series.year_began, is_comics_publication=True)


def _empty_series(catalog, name):
    """Return a new comics series with no issues, which can be deleted."""
    return _series(catalog.base_series.publisher,
                   catalog.base_series.language, name, 2001, 0)


@pytest.mark.django_db
def test_no_record_in_a_series_pending_deletion(client, indexer, catalog,
                                                any_indexer):
    """Add Also Known As Issue In Series With ID refuses a series whose
    deletion is in the queue, as Add Issue does, both when the button is
    clicked and when its form is saved after the deletion was queued.

    Add Issue refuses such a series with 'Cannot add an issue since
    "<series>" is deleted or pending deletion.' A record is a row of the
    second series (#1179: "These records are rows of gcd_issue"); a
    record added there stays live in a series that the queued deletion
    then deletes.
    """
    changeset = _page_reserve(client, catalog.plain)
    form = _button(client, changeset, ADD_BUTTON)
    button = next(s for s in form['submits'] if s[1] == ADD_BUTTON)
    queued = _empty_series(catalog, 'Closing Series')
    _queue_deletion(any_indexer, queued)
    later = _empty_series(catalog, 'Later Closing Series')
    record_form = _record_form(client.get(
        form['action'], _data(form, submit=button, series_id=later.id)))
    assert record_form is not None, 'no record form for a live series'
    _queue_deletion(any_indexer, later)

    clicked = client.get(form['action'],
                         _data(form, submit=button, series_id=queued.id))
    submit = next(s for s in record_form['submits']
                  if not (s[0] or '').startswith('cancel'))
    saved = client.post(record_form['action'], _data(
        record_form, submit=submit, after='', number='1'))

    assert 'is deleted or pending deletion' in _text(clicked)
    assert _record_form(clicked) is None
    assert 'is deleted or pending deletion' in _text(saved)
    assert not IssueRevision.objects.filter(
        relation_type=ALSO_KNOWN_AS, changeset=changeset).exists()


# T12: the issue and the record added in the same change stay apart


@pytest.mark.django_db
def test_no_move_into_the_series_of_a_new_record(client, indexer, catalog):
    """Move To Series With ID refuses the series of the record that the
    same change adds; a move to another series is still offered.

    #1179: the record names the issue "in a second series"; the add
    button refuses the series of the issue ("The other name of an issue
    is in another series."), and a move into the series of an approved
    record is refused. Test Series #2 gets the record Second Series #33
    in its change; a move of #2 into Second Series is refused, a move
    into Third Series is asked for confirmation.
    """
    changeset = _page_reserve(client, catalog.plain)
    changeset = _add_record(client, changeset, catalog.second,
                            catalog.numbers['13'], '33')
    revision = _base_revision(changeset, catalog.plain)
    third = _empty_series(catalog, 'Third Series')
    form = _button(client, changeset, MOVE_BUTTON)
    button = next(s for s in form['submits'] if s[1] == MOVE_BUTTON)

    def confirm_form(series):
        """Click Move To Series With ID with the id of `series`; return
        the confirmation form of the move, or None."""
        page = client.get(form['action'],
                          _data(form, submit=button, series_id=series.id))
        assert page.status_code == 200
        return page, _form_to(page, reverse(
            'move_issue', kwargs={'issue_revision_id': revision.id,
                                  'series_id': series.id}))

    refused, refused_form = confirm_form(catalog.second)
    _, offered_form = confirm_form(third)

    assert refused_form is None
    assert 'remove that record first' in _text(refused)
    assert offered_form is not None
    assert IssueRevision.objects.get(id=revision.id).series == \
        catalog.base_series
