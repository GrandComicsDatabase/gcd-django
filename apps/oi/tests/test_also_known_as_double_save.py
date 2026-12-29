"""Two clicks on Save New Also Known As Issue at the same moment.

Sources:
- issue #1179 and ballot 179: an issue has two pairs of series name and
  number, so one "also known as" record;
- the docstring of can_add_also_known_as: "One record per issue".
"""
import threading

import pytest
from django.db import connections, transaction

from apps.oi.models import CTYPES, IssueRevision
from apps.oi.tests.lock_waits import wait_for_lock_waits
from apps.oi.tests.test_also_known_as_change_pages import (
    _page_reserve, _text)
from apps.oi.tests.test_also_known_as_editing import (
    _data, _edit_page, _open_add_form, _record_form, catalog, indexer)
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


@pytest.mark.django_db(transaction=True)
def test_two_clicks_on_save_add_one_record(client, indexer, catalog):
    """The second click reaches the site before the first one is
    committed: it waits, finds the record of the first and adds none, and
    the change page opens with that one record."""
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
    assert results[1].status_code == 200
    assert ('This issue can get no other series name and number in this '
            'change.') in _text(results[1])
    changeset.refresh_from_db()
    assert changeset.change_type == CTYPES['variant_add']
    assert _edit_page(client, changeset).status_code == 200
