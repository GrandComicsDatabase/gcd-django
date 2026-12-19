"""Exercise private weekly staging with a controlled UTC clock."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from scripts.catalog_export.delta import apply_delta
from scripts.catalog_export.parity import compare
from scripts.catalog_export.reader import TABLES
from scripts.catalog_export.sqlite import build_sqlite
from scripts.catalog_export.weekly import (
    eligible_deltas,
    plan_updates,
    read_release,
    stage_week,
)

START = datetime(2026, 12, 1, 4, tzinfo=UTC)
WEEK = timedelta(weeks=1)


def receipt(folder):
    """Read the release index, not the private extraction receipt."""
    return json.loads((folder / 'release.json').read_text())


class WeeklyFixture(unittest.TestCase):
    """Build real weekly bundles against a tiny synthetic catalog."""

    def setUp(self):
        """Replace only the database adapter."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.source = self.enterContext(
            patch(
                'scripts.catalog_export.package.extract_sqlite',
                side_effect=self.build,
            )
        )

    def build(self, path, *, on_snapshot):
        """Always include the full catalog shape and a changing row."""

        def read(send):
            on_snapshot(self.at)
            counts = dict.fromkeys((t.name for t in TABLES), 0)
            send('gcd_biblio_entry', [(1, None, 0, self.value, '')])
            counts['gcd_biblio_entry'] = 1
            return counts

        return build_sqlite(path, read)

    def week(self, number, previous=None, *, value=None, delay=timedelta()):
        """Simulate a snapshot followed by a private release time."""
        self.at = START + number * WEEK
        self.value = str(number) if value is None else value
        return stage_week(
            self.root,
            previous=previous,
            as_of=self.at + delay,
        )


class WeeklyTests(WeeklyFixture):
    """Check ZIP, delta, replay and retention across weekly snapshots."""

    def test_nine_weeks(self):
        """Replay R0 through R8; only R1 through R9 remains a week later."""
        first = self.week(0)
        self.assertEqual(receipt(first)['deltas'], [])
        folder = first
        for n in range(1, 9):
            folder = self.week(n, folder)
            if n == 1:
                next_week = receipt(folder)
        state = receipt(folder)
        links = eligible_deltas(state, now=START + 8 * WEEK)
        self.assertEqual(len(links), 8)
        self.assertEqual(
            links[0]['from_release_id'], receipt(first)['release_id']
        )
        with ZipFile(first / 'current_sqlite.zip') as z:
            db = Path(z.extract('2026-12-01.db', self.root))
        for i, link in enumerate(links):
            updated = self.root / f'updated-{i}.db'
            archive = folder / f'delta-{link["delta_id"]}.zip'
            apply_delta(db, archive, updated, link['sha256'])
            db = updated
        with ZipFile(folder / 'current_sqlite.zip') as z:
            expected = Path(z.extract(f'{folder.name}.db', self.root))
        compare(expected, db)
        cutoff = START + 9 * WEEK
        before = cutoff - timedelta(microseconds=1)
        self.assertEqual(eligible_deltas(state, now=before), links)
        self.assertEqual(eligible_deltas(state, now=cutoff), links[1:])
        ninth = self.week(9, folder)
        current = receipt(ninth)['deltas']
        self.assertIsNone(
            plan_updates(receipt(first), receipt(ninth), now=cutoff)
        )
        self.assertEqual(
            plan_updates(next_week, receipt(ninth), now=cutoff), current
        )
        self.assertEqual(len(current), 8)
        self.assertEqual(current[:-1], links[1:])
        self.assertEqual(len(list(ninth.glob('delta-*.zip'))), 8)
        self.assertFalse(
            (ninth / f'delta-{links[0]["delta_id"]}.zip').exists()
        )
        self.assertEqual(self.source.call_count, 10)

    def test_chain_limit_before_clock_expiry(self):
        """A late first release cannot squeeze nine patches into a bundle."""
        folder = self.week(1, self.week(0), delay=timedelta(hours=1))
        for n in range(2, 9):
            folder = self.week(n, folder)
        current = eligible_deltas(receipt(folder), now=START + 9 * WEEK)
        self.assertEqual(len(current), 8)
        new = self.week(9, folder)
        self.assertEqual(receipt(new)['deltas'][:-1], current[1:])

    def test_plan(self):
        """Require identity and a strictly smaller compatible transfer."""
        first = self.week(0)
        second = self.week(1, first, value='0')
        third = self.week(2, second)
        current = receipt(third)
        before = receipt(first)
        now = START + 2 * WEEK
        last = current['deltas'][-1]
        self.assertEqual(plan_updates(before, current, now=now), [last])
        self.assertEqual(plan_updates(before, receipt(second), now=now), [])
        self.assertIsNone(plan_updates(None, current, now=now))
        for key in ('release_id', 'content_sha256', 'contract_version'):
            invalid = {**before, key: '0' * 64}
            self.assertIsNone(plan_updates(invalid, current, now=now))
        current['size_bytes'] = last['size_bytes']
        self.assertIsNone(plan_updates(before, current, now=now))

    def test_invalid_clock(self):
        """Do not stage a snapshot using a naive or future clock."""
        with self.assertRaises(ValueError):
            stage_week(
                self.root, previous=None, as_of=START.replace(tzinfo=None)
            )
        for delay in (-WEEK, -timedelta(microseconds=1)):
            with self.subTest(delay=delay), self.assertRaises(ValueError):
                self.week(0, delay=delay)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_source_observation(self):
        """Keep the read time distinct from publication, even within a day."""
        folder = self.week(0, delay=timedelta(minutes=20))
        state = read_release(folder)
        self.assertEqual(state['snapshot_at'], '2026-12-01T04:00:00Z')
        self.assertEqual(state['published_at'], '2026-12-01T04:20:00Z')
        state['snapshot_at'] = state['published_at']
        (folder / 'release.json').write_text(json.dumps(state))
        with self.assertRaises(ValueError):
            read_release(folder)

    def test_delayed_expiry_and_unchanged_snapshot(self):
        """A delayed release keeps its clock; equal content has a new ID."""
        first = self.week(0)
        delay = timedelta(hours=5)
        second = self.week(1, first, value='0', delay=delay)
        (link,) = receipt(second)['deltas']
        self.assertEqual(
            link['base_content_sha256'], link['target_content_sha256']
        )
        self.assertNotEqual(link['from_release_id'], link['to_release_id'])
        cutoff = START + 9 * WEEK + delay
        state = receipt(second)
        self.assertEqual(eligible_deltas(state, now=cutoff - delay), [link])
        self.assertEqual(eligible_deltas(state, now=cutoff), [])
        with self.assertRaises(FileExistsError):
            self.week(1, first, delay=delay + timedelta(hours=1))
        self.assertEqual(receipt(second), state)

    def test_missed_week_and_policy_change(self):
        """Reset on planned discontinuity, never bridge a missing week."""
        first = self.week(0)
        gap = self.week(2, first)
        self.assertEqual(receipt(gap)['deltas'], [])
        with patch('scripts.catalog_export.weekly.DELTA_VERSION', 2):
            changed = self.week(3, gap)
        self.assertEqual(receipt(changed)['deltas'], [])

    def test_unchanged_weeks(self):
        """Two empty patches may have identical bytes but distinct lives."""
        second = self.week(1, self.week(0), value='0')
        third = self.week(2, second, value='0')
        state = receipt(third)
        first, last = state['deltas']
        self.assertNotEqual(first['delta_id'], last['delta_id'])
        self.assertEqual(len(list(third.glob('delta-*.zip'))), 2)
        for invalid in (first['delta_id'], '../escape'):
            last['delta_id'] = invalid
            with self.assertRaises(ValueError):
                eligible_deltas(state, now=START + 2 * WEEK)

    def test_mislabeled_patch(self):
        """Check even the oldest edge against its retained ZIP manifest."""
        prior = self.week(1, self.week(0))
        state = receipt(prior)
        state['deltas'][0]['base_content_sha256'] = 'f' * 64
        (prior / 'release.json').write_text(json.dumps(state))
        with self.assertRaises(ValueError):
            self.week(2, prior)
        self.assertFalse((self.root / '2026-12-15').exists())

    def test_broken_delta_aborts(self):
        """A replay failure must not silently fall back to full-only."""
        first = self.week(0)
        before = receipt(first)
        with patch(
            'scripts.catalog_export.weekly.compare',
            side_effect=AssertionError('drift'),
        ):
            with self.assertRaisesRegex(AssertionError, 'drift'):
                self.week(1, first)
        self.assertEqual(list(self.root.iterdir()), [first])
        self.assertEqual(receipt(first), before)
        self.assertEqual(len(receipt(self.week(1, first))['deltas']), 1)

    def test_misdated_previous(self):
        """A damaged date is not a legitimate missed week."""
        first = self.week(0)
        state = receipt(first)
        state['snapshot'] = '2026-11-30'
        (first / 'release.json').write_text(json.dumps(state))
        with self.assertRaises(ValueError):
            self.week(1, first)
        self.assertEqual(list(self.root.iterdir()), [first])

    def test_prior_full_size(self):
        """Do not build on transfer metadata that disagrees with its ZIP."""
        first = self.week(0)
        state = receipt(first)
        state['size_bytes'] += 1
        (first / 'release.json').write_text(json.dumps(state))
        with self.assertRaises(ValueError):
            self.week(1, first)
        self.assertEqual(list(self.root.iterdir()), [first])

    def test_prior_corruption(self):
        """Block a damaged eligible chain, leaving previous files alone."""
        second = self.week(1, self.week(0))
        archive = next(second.glob('delta-*.zip'))
        archive.write_bytes(b'incomplete')
        with self.assertRaises(ValueError):
            self.week(2, second)
        self.assertFalse((self.root / '2026-12-15').exists())
        self.assertEqual(archive.read_bytes(), b'incomplete')

    def test_bad_ancestry(self):
        """Release IDs and hashes must agree, even at constant content."""
        third = self.week(2, self.week(1, self.week(0)))
        for key in ('from_release_id', 'base_content_sha256', 'expires_at'):
            state = receipt(third)
            state['deltas'][1][key] = state['deltas'][0][key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                eligible_deltas(state, now=START + 2 * WEEK)
