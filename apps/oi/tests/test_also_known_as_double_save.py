"""Two clicks on Save New Also Known As Issue at the same moment.

Sources:
- issue #1179 and ballot 179: an issue has two pairs of series name and
  number, so one "also known as" record;
- the docstring of can_add_also_known_as: "One record per issue".
"""
import threading

import pytest
from django.db import connections, transaction
from django.urls import reverse

from apps.gcd.tests.test_also_known_as_pages import _read
from apps.oi.models import CTYPES, IssueRevision
from apps.oi.tests.lock_waits import wait_for_lock_waits
from apps.oi.tests.test_also_known_as_change_pages import (
    _add_variant, _page_reserve, _text)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _open_add_form, _post_record, _record_form, catalog, indexer)
from apps.oi.tests.test_change_state_races import _client, _run

# the fixtures of the shared file, which pytest finds by these names
__all__ = ['catalog', 'indexer']

ALSO_KNOWN_AS = 2


def _post_and_hold(call, results, saved, release):
    """Keep the response of call at results[0], and commit what it saved
    only after release."""
    try:
        with transaction.atomic():
            results[0] = call()
            saved.set()
            release.wait(60)
    finally:
        saved.set()
        connections.close_all()


def _refused(client, response, changeset, text):
    """Follow a refused save to its error page, which holds text and the
    link to the change; return the text of the page the link opens."""
    if response.status_code == 302:
        response = client.get(response.url)
    page = _read(response)
    assert text in page.text
    links = [href for href, name in page.links
             if name == 'Return to changeset.']
    assert links == [reverse('edit', kwargs={'id': changeset.id})]
    change_page = client.get(links[0])
    assert change_page.status_code == 200
    return _text(change_page)


@pytest.mark.django_db(transaction=True)
def test_two_clicks_on_save_add_one_record(client, indexer, catalog):
    """The second click reaches the site before the first one is
    committed: it waits, finds the record of the first and adds none. Its
    page says so and leads to the change page, which shows the record."""
    changeset = _page_reserve(client, catalog.base)
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    save = next(submit for submit in form['submits']
                if not (submit[0] or '').startswith('cancel'))
    data = _data(form, submit=save, after=catalog.numbers['13'].id,
                 number='33')
    first, second = _client(indexer), _client(indexer)
    results = [None, None]
    saved, release = threading.Event(), threading.Event()
    threads = [
        threading.Thread(target=_post_and_hold, args=(
            lambda: first.post(form['action'], data), results, saved,
            release)),
        threading.Thread(target=_run, args=(
            results, 1, lambda: second.post(form['action'], data)))]

    threads[0].start()
    try:
        assert saved.wait(30)
        threads[1].start()
        wait_for_lock_waits('oi_changeset')
    finally:
        release.set()
        for thread in threads:
            if thread.ident:
                thread.join(60)

    assert results[0].status_code == 302
    records = IssueRevision.objects.filter(changeset=changeset,
                                           relation_type=ALSO_KNOWN_AS)
    assert [record.number for record in records] == ['33']
    changeset.refresh_from_db()
    assert changeset.change_type == CTYPES['variant_add']
    change_page = _refused(
        client, results[1], changeset,
        'This change already holds the other series name and number of this '
        'issue.')
    assert 'Second Series' in change_page and '33' in change_page


@pytest.mark.django_db
def test_refusal_in_a_change_with_a_variant_names_no_record(client, indexer,
                                                            catalog):
    """A change that got a variant after the form was opened holds no
    "also known as" record, and the refusal does not say that it does."""
    changeset = _page_reserve(client, catalog.base)
    form = _record_form(_open_add_form(client, changeset, catalog.second))
    changeset = _add_variant(client, changeset, catalog.base)

    response = _post_record(client, form, catalog.numbers['13'], '33')

    _refused(client, response, changeset,
             'This issue can get no other series name and number in this '
             'change.')
    assert not IssueRevision.objects.filter(
        changeset=changeset, relation_type=ALSO_KNOWN_AS).exists()
