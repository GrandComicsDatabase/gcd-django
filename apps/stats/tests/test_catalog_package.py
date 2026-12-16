"""Check the independent snapshot-to-ZIP path without a MySQL server."""

import json
import unittest
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from apps.stats.tests.sqlite_delta import apply_delta, build_delta
from apps.stats.tests.sqlite_parity import compare, open_dump
from scripts.catalog_export.package import stage_sqlite
from scripts.catalog_export.reader import TABLES
from scripts.catalog_export.sqlite import build_sqlite


class StageTests(unittest.TestCase):
    """Keep the snapshot real except for the source of typed rows."""

    def setUp(self):
        """Stage each independent run under a new private parent."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.at = datetime(2026, 12, 1, 23, 59, 59, tzinfo=UTC)
        self.rows = [(1, None, 0, 'First', ''), (2, None, 0, 'Gone', '')]
        self.folder = self.root / '2026-12-01'
        self.archive = self.folder / 'current_sqlite.zip'
        self.receipt = self.folder / 'manifest.json'
        self.enterContext(
            patch('scripts.catalog_export.package.extract_sqlite', self.build)
        )

    def build(self, path, *, on_snapshot, **options):
        """Feed one snapshot and report all table counts."""

        def read(send):
            on_snapshot(self.at)
            counts = dict.fromkeys((t.name for t in TABLES), 0)
            send('gcd_biblio_entry', self.rows)
            counts['gcd_biblio_entry'] = len(self.rows)
            return counts

        return build_sqlite(path, read)

    def test_package(self):
        """Date by the server's UTC observation, not the job's finish."""
        with patch('zipfile.ZIP64_LIMIT', 500):
            path, built = stage_sqlite(self.root, password='private-marker')
        self.assertTrue(built)
        self.assertEqual(path, self.archive)
        self.assertEqual(list(self.root.iterdir()), [self.folder])
        self.assertCountEqual(self.folder.iterdir(), [path, self.receipt])
        self.assertEqual(self.folder.stat().st_mode & 0o077, 0)
        with ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ['2026-12-01.db'])
            (info,) = archive.infolist()
            self.assertEqual(info.compress_type, ZIP_DEFLATED)
            self.assertGreaterEqual(info.extract_version, 45)
            data = archive.read(info)
        raw = self.receipt.read_text()
        self.assertNotIn('private-marker', raw)
        receipt = json.loads(raw)
        self.assertNotIn('mysql_sha256', receipt)
        self.assertEqual(receipt['snapshot'], '2026-12-01')
        self.assertEqual(receipt['snapshot_at'], '2026-12-01T23:59:59Z')
        self.assertEqual(receipt['source'], 'mysql-snapshot')
        self.assertEqual(receipt['sqlite_sha256'], sha256(data).hexdigest())
        self.assertEqual(receipt['sqlite_bytes'], len(data))
        self.assertEqual(receipt['zip_bytes'], path.stat().st_size)
        self.assertEqual(
            receipt['zip_sha256'], sha256(path.read_bytes()).hexdigest()
        )
        self.assertEqual(len(receipt['rows']), 79)
        self.assertEqual(receipt['rows']['gcd_biblio_entry'], 2)
        self.assertEqual(receipt['rows']['gcd_story'], 0)

    def test_verified_repeat_and_conflict(self):
        """Re-extract on retry, but never overwrite a date."""
        stage_sqlite(self.root)
        original = self.archive.read_bytes()
        manifest = self.receipt.read_bytes()
        self.at -= timedelta(minutes=1)
        self.assertEqual(stage_sqlite(self.root), (self.archive, False))
        # Keep the keys, row count and text length identical.
        self.rows[0] = (1, None, 0, 'Other', '')
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)
        self.assertEqual(self.archive.read_bytes(), original)
        self.assertEqual(self.receipt.read_bytes(), manifest)
        self.assertEqual(list(self.root.iterdir()), [self.folder])

    def test_observation_clock(self):
        """Keep fractions, reject naive clocks and missing timestamps."""
        self.at = self.at.replace(tzinfo=None)
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)
        self.at = self.at.replace(tzinfo=UTC, microsecond=123456)
        stage_sqlite(self.root)
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(
            receipt.pop('snapshot_at'), '2026-12-01T23:59:59.123456Z'
        )
        self.receipt.write_text(json.dumps(receipt))
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)

    def test_corrupt_repeat(self):
        """Check stored counts, archive bytes and compressed contents."""
        stage_sqlite(self.root)
        receipt = json.loads(self.receipt.read_text())
        bad = dict(receipt, rows=dict(receipt['rows'], gcd_story=1))
        self.receipt.write_text(json.dumps(bad))
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)
        self.receipt.write_text(json.dumps(receipt))
        with ZipFile(self.archive, 'w', ZIP_DEFLATED) as archive:
            archive.writestr('2026-12-01.db', b'wrong database')
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)
        receipt['zip_sha256'] = sha256(self.archive.read_bytes()).hexdigest()
        receipt['zip_bytes'] = self.archive.stat().st_size
        self.receipt.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, 'readback'):
            stage_sqlite(self.root)

    def test_incomplete_receipt(self):
        """Do not reuse a direct package with missing size information."""
        stage_sqlite(self.root)
        receipt = json.loads(self.receipt.read_text())
        del receipt['zip_bytes']
        self.receipt.write_text(json.dumps(receipt))
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)

    def test_overlap_and_linked_release(self):
        """Keep a competing job's lock and reject linked destinations."""
        lock = self.root / '.sqlite-package.lock'
        lock.mkdir()
        with self.assertRaises(FileExistsError):
            stage_sqlite(self.root)
        self.assertTrue(lock.is_dir())
        lock.rmdir()
        self.folder.symlink_to(self.root / 'absent')
        with self.assertRaises(ValueError):
            stage_sqlite(self.root)
        self.assertTrue(self.folder.is_symlink())

    def test_linked_files(self):
        """Even matching files must belong to this release."""
        stage_sqlite(self.root)
        for path in (self.archive, self.receipt):
            with self.subTest(name=path.name):
                outside = path.rename(self.root / path.name)
                path.symlink_to(outside)
                with self.assertRaises(ValueError):
                    stage_sqlite(self.root)
                self.assertTrue(path.is_symlink())
                path.unlink()
                outside.rename(path)

    def test_failure_before_rename(self):
        """Do not leave a partial release or displace a previous one."""
        stage_sqlite(self.root)
        original = self.archive.read_bytes()
        self.at += timedelta(days=7)
        for target in (
            'scripts.catalog_export.package.extract_sqlite',
            'scripts.sqlite_package._verify',
        ):
            with self.subTest(target=target):
                with patch(target, side_effect=OSError('interrupted')):
                    with self.assertRaisesRegex(OSError, 'interrupted'):
                        stage_sqlite(self.root)
                self.assertEqual(list(self.root.iterdir()), [self.folder])
                self.assertEqual(self.archive.read_bytes(), original)

    def test_two_packaged_weeks(self):
        """Rehearse a delta from actual ZIP members, not the writer files."""
        first, _ = stage_sqlite(self.root)
        self.at += timedelta(days=7)
        self.rows = [(1, None, 0, 'Changed', ''), (3, None, 0, 'New', '')]
        second, _ = stage_sqlite(self.root)
        with ZipFile(first) as old, ZipFile(second) as new:
            base = Path(old.extract('2026-12-01.db', self.root))
            target = Path(new.extract('2026-12-08.db', self.root))
        delta = self.root / 'delta.zip'
        rebuilt = self.root / 'rebuilt.db'
        result = build_delta(base, target, delta)
        self.assertEqual(
            (result.inserted, result.updated, result.deleted), (1, 1, 1)
        )
        apply_delta(base, delta, rebuilt, result.sha256)
        compare(target, rebuilt)
        with open_dump(rebuilt) as db:
            self.assertEqual(
                db.execute(
                    'SELECT * FROM gcd_biblio_entry ORDER BY 1'
                ).fetchall(),
                self.rows,
            )
