"""The editing queue names a change that adds an "also known as" record.

Sources: #1179: "the change goes through the editing queue like any
issue change" and "These records are not variant issues". The
bracket label of a variant_add changeset follows the relation type
of its added revision: "[VARIANT + BASE]" unchanged for variants and
"[ALSO KNOWN AS + BASE]" for a record; the changeset name ends with
"[Variant]" or "[Also Known As]". The queries of the queue do not
grow with the number of such changes.
"""

import pytest
from django.contrib.auth.models import Permission
from django.db import connection, reset_queries
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.gcd.models import Issue, Publisher, Series
from apps.oi import states
from apps.oi.models import CTYPES, Changeset, IssueRevision

pytestmark = pytest.mark.django_db

ALSO_KNOWN_AS = 2


@pytest.fixture
def pending_reader(any_indexer):
    """An indexer who may see the pending queue."""
    any_indexer.user_permissions.add(Permission.objects.get(
        codename='can_reserve', content_type__app_label='indexer'))
    return any_indexer


@pytest.fixture
def series(any_country, any_language):
    """Test Series and Second Series of one publisher."""
    publisher = Publisher.objects.create(
        name='Test Publisher', country=any_country, year_began=1990)
    return [Series.objects.create(
        name=name, sort_name=name, publisher=publisher, country=any_country,
        language=any_language, year_began=year)
        for name, year in (('Test Series', 2026), ('Second Series', 1995))]


def _pending_change(indexer, series, number, record):
    """Return a pending change adding a variant or a record of a new
    issue `number` of Test Series, with its base issue."""
    base_series, second = series
    base = Issue.objects.create(series=base_series, number=str(number),
                                sort_code=number)
    changeset = Changeset.objects.create(
        state=states.PENDING, indexer=indexer,
        change_type=CTYPES['variant_add'])
    IssueRevision.objects.create(changeset=changeset, series=base_series,
                                 number=str(number), issue=base)
    if record:
        IssueRevision.objects.create(
            changeset=changeset, series=second, number=str(30 + number),
            variant_of=base, relation_type=ALSO_KNOWN_AS)
    else:
        IssueRevision.objects.create(
            changeset=changeset, series=base_series, number=str(number),
            variant_of=base, variant_name='Cover B')
    return changeset


def _pending_queue(client, reader):
    """Return the page of the pending queue and its number of queries."""
    client.force_login(reader)
    reset_queries()
    with CaptureQueriesContext(connection) as queries:
        response = client.get(reverse('pending'))
    assert response.status_code == 200
    return response.content.decode(response.charset), len(queries)


def test_queue_labels_a_record_change_as_also_known_as(
        client, pending_reader, series):
    """A change with a record reads "[ALSO KNOWN AS + BASE]", a change
    with a variant still "[VARIANT + BASE]"."""
    _pending_change(pending_reader, series, 1, record=True)

    html, _ = _pending_queue(client, pending_reader)

    assert '[ALSO KNOWN AS + BASE]' in html
    assert '[VARIANT + BASE]' not in html

    _pending_change(pending_reader, series, 2, record=False)
    html, _ = _pending_queue(client, pending_reader)
    assert html.count('[ALSO KNOWN AS + BASE]') == 1
    assert html.count('[VARIANT + BASE]') == 1


def test_changeset_name_ends_with_its_relation_type(pending_reader, series):
    """The name of a change with a record ends with "[Also Known As]",
    of a change with a variant with "[Variant]"."""
    record = _pending_change(pending_reader, series, 1, record=True)
    variant = _pending_change(pending_reader, series, 2, record=False)

    assert str(record).endswith(' [Also Known As]')
    assert '[Variant]' not in str(record)
    assert str(variant).endswith(' [Variant]')


def test_queue_queries_do_not_grow_with_record_changes(
        client, pending_reader, series):
    """The queue with 10 changes adding records runs as many queries as
    with 1: a row reads its name and label without queries of its own.

    A queue row costs no more queries than today. Speed: every request
    within 1 s on production, the queries of a request few and constant
    in the items. Nothing is deleted here, so
    the test does not depend on the models other test files load.
    """
    _pending_change(pending_reader, series, 1, record=True)
    # the first page also fills the caches of the site
    _pending_queue(client, pending_reader)
    html, one = _pending_queue(client, pending_reader)
    assert html.count('[ALSO KNOWN AS + BASE]') == 1
    for number in range(2, 11):
        _pending_change(pending_reader, series, number, record=True)

    html, ten = _pending_queue(client, pending_reader)

    assert html.count('[ALSO KNOWN AS + BASE]') == 10
    assert ten == one


def test_queue_names_the_added_issue_of_the_change(
        client, pending_reader, series):
    """The queue name of a change with a record is the record, its
    second series and number; of a change with a variant, the variant
    with its name. The pending queue shows both names."""
    base_series, second = series
    record = _pending_change(pending_reader, series, 1, record=True)
    variant = _pending_change(pending_reader, series, 2, record=False)

    assert record.queue_name() == '%s #31' % second
    assert variant.queue_name() == '%s #2 [Cover B]' % base_series
    html, _ = _pending_queue(client, pending_reader)
    assert '%s #31' % second in html
    assert '%s #2 [Cover B]' % base_series in html
