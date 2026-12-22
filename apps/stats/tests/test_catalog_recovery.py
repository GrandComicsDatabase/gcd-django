"""Rehearse selecting and recovering private weekly bundles, not live files."""

import errno
import json
import multiprocessing
import os
from contextlib import closing
from unittest.mock import patch

from apps.stats.tests.test_catalog_weekly import (
    START,
    WEEK,
    WeeklyFixture,
    receipt,
)
from scripts.catalog_export.recovery import STATE, pin, select_week, selected


def _stop_worker(root, target, after):
    """Exit a disposable child at the selection rename, without finally."""
    replace = os.replace

    def stop(*args):
        if after:
            replace(*args)
        os._exit(73)

    with patch('scripts.catalog_export.recovery.os.replace', stop):
        select_week(root, target, expected=1, now=START + WEEK)


class RecoveryTests(WeeklyFixture):
    """Interrupt the last step without repeating any database reads."""

    def setUp(self):
        """Start from a verified full snapshot and an unselected successor."""
        super().setUp()
        self.first = self.week(0)
        self.assertIsNone(selected(self.root, now=START))
        self.one = select_week(
            self.root, pin(self.first), expected=0, now=START
        )
        self.second = self.week(1, self.first)
        self.target = pin(self.second)

    def advance(self, *, now=START + WEEK):
        """Retry exactly the same selection request."""
        return select_week(self.root, self.target, expected=1, now=now)

    def test_no_space_before_switch(self):
        """A failed rename leaves the previous choice intact and retryable."""
        with (
            patch(
                'scripts.catalog_export.recovery.os.replace',
                side_effect=OSError(errno.ENOSPC, 'simulated disk full'),
            ),
            self.assertRaises(OSError),
        ):
            self.advance()
        self.assertEqual(selected(self.root, now=START + WEEK), self.one)
        two = self.advance()
        self.assertEqual(two.release, receipt(self.second))
        self.assertEqual(two.next_base, self.second)
        self.assertEqual(self.source.call_count, 2)

    def test_lost_acknowledgment(self):
        """An interrupted acknowledgment never reissues a release or patch."""
        replace = os.replace

        def interrupt(*args):
            replace(*args)
            raise KeyboardInterrupt

        with (
            patch(
                'scripts.catalog_export.recovery.os.replace',
                side_effect=interrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.advance()
        chosen = selected(self.root, now=START + WEEK)
        self.assertEqual(chosen.revision, 2)
        self.assertEqual(chosen.release, receipt(self.second))
        self.assertEqual(self.advance(now=START + 2 * WEEK), chosen)
        later = self.advance(now=START + 9 * WEEK)
        self.assertEqual(later.revision, 2)
        self.assertEqual(later.release['deltas'], [])
        self.assertEqual(len(receipt(self.second)['deltas']), 1)
        self.assertEqual(self.source.call_count, 2)

    def test_recheck_staged_bytes(self):
        """Corrupt full or delta bytes cannot move the last-good pointer."""
        for file in (
            self.second / 'current_sqlite.zip',
            next(self.second.glob('delta-*.zip')),
        ):
            with self.subTest(file=file.name):
                original = file.read_bytes()
                file.write_bytes(b'incomplete')
                with self.assertRaises(ValueError):
                    self.advance()
                self.assertEqual(
                    selected(self.root, now=START + WEEK), self.one
                )
                file.write_bytes(original)

    def abrupt_exit(self, after):
        """Observe the selected files after a worker dies with its lock."""
        worker = multiprocessing.get_context('spawn').Process(
            target=_stop_worker, args=(self.root, self.target, after)
        )
        with closing(worker):
            worker.start()
            worker.join(timeout=15)
            if worker.is_alive():
                worker.terminate()
                worker.join(timeout=5)
            self.assertEqual(worker.exitcode, 73)
        view = selected(self.root, now=START + WEEK)
        self.assertEqual(
            view.release, receipt(self.second if after else self.first)
        )
        with self.assertRaises(FileExistsError):
            self.advance()
        self.assertTrue((self.root / '.sqlite-package.lock').is_dir())

    def test_process_exit_before_switch(self):
        """An abandoned candidate cannot become current by discovery."""
        self.abrupt_exit(False)

    def test_process_exit_after_switch(self):
        """The whole new selection is readable before cleanup."""
        self.abrupt_exit(True)

    def test_invalid_selection(self):
        """A damaged state file is never a first installation."""
        path = self.root / STATE
        path.write_text('null')
        with self.assertRaises(ValueError):
            selected(self.root, now=START)
        with self.assertRaises(ValueError):
            select_week(self.root, pin(self.first), expected=0, now=START)
        self.assertEqual(path.read_text(), 'null')

    def test_busy_lock(self):
        """A concurrent or abandoned lock requires inspection, not removal."""
        lock = self.root / '.sqlite-package.lock'
        lock.mkdir()
        with self.assertRaises(FileExistsError):
            self.advance()
        self.assertTrue(lock.is_dir())
        self.assertEqual(selected(self.root, now=START + WEEK), self.one)

    def test_interrupt_staging(self):
        """Cancellation before a completed bundle requires a fresh read."""
        chosen = self.advance()
        with (
            patch(
                'scripts.catalog_export.weekly.compare',
                side_effect=KeyboardInterrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.week(2, self.second)
        self.assertEqual(selected(self.root, now=START + 2 * WEEK), chosen)
        self.assertFalse((self.root / '2026-12-15').exists())
        again = self.week(2, self.second)
        self.assertEqual(self.source.call_count, 4)
        self.assertEqual(len(receipt(again)['deltas']), 2)

    def test_rollback_resets_chain(self):
        """Restore a prior full without reviving any of its older patches."""
        self.advance()
        third = self.week(2, self.second)
        current = select_week(
            self.root, pin(third), expected=2, now=START + 2 * WEEK
        )
        saved = receipt(self.second)
        now = START + 3 * WEEK
        with self.assertRaises(ValueError):
            select_week(
                self.root, pin(self.first), expected=3, now=now, rollback=True
            )
        self.assertEqual(selected(self.root, now=now), current)
        back = select_week(
            self.root, self.target, expected=3, now=now, rollback=True
        )
        self.assertEqual(back.revision, 4)
        self.assertEqual(back.release, dict(saved, deltas=[]))
        self.assertIsNone(back.next_base)
        self.assertEqual(receipt(self.second), saved)
        self.assertEqual(
            select_week(
                self.root, self.target, expected=3, now=now, rollback=True
            ),
            back,
        )
        for expected in (2, 4):
            with self.assertRaises(ValueError):
                select_week(self.root, pin(third), expected=expected, now=now)
        linked = self.week(3, third)
        with self.assertRaises(ValueError):
            select_week(self.root, pin(linked), expected=4, now=now)
        with self.assertRaises(FileExistsError):
            self.week(3, back.next_base)
        self.assertEqual(selected(self.root, now=now), back)
        fresh = self.week(4, back.next_base)
        restored = select_week(
            self.root, pin(fresh), expected=4, now=START + 4 * WEEK
        )
        self.assertEqual(restored.release['deltas'], [])
        self.assertEqual(restored.next_base, fresh)

    def test_corrupt_rollback_target(self):
        """Even a previously approved full must pass readback again."""
        chosen = self.advance()
        (self.first / 'current_sqlite.zip').write_bytes(b'bad')
        with self.assertRaises(ValueError):
            select_week(
                self.root,
                pin(self.first),
                expected=2,
                now=START + WEEK,
                rollback=True,
            )
        self.assertEqual(selected(self.root, now=START + WEEK), chosen)

    def test_unrelated_base(self):
        """Identical base bytes from a different release cannot be spliced."""
        record = receipt(self.second)
        record['deltas'][0]['from_release_id'] = '0' * 32
        (self.second / 'release.json').write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            select_week(
                self.root, pin(self.second), expected=1, now=START + WEEK
            )
        self.assertEqual(selected(self.root, now=START + WEEK), self.one)

    def test_retry_verifies_again(self):
        """Even a matching retry must reject damaged bytes."""
        self.advance()
        next(self.second.glob('delta-*.zip')).write_bytes(b'bad')
        with self.assertRaises(ValueError):
            self.advance()
        self.assertEqual(self.source.call_count, 2)

    def test_swapped_metadata(self):
        """A different, valid-looking release may not replace a pinned one."""
        record = receipt(self.second)
        record['release_id'] = '1' * 32
        record['deltas'][-1]['to_release_id'] = record['release_id']
        (self.second / 'release.json').write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            self.advance()
        self.assertEqual(selected(self.root, now=START + WEEK), self.one)
