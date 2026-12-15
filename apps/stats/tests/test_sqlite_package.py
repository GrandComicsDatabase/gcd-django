"""Rehearse the offline SQLite packaging job with a tiny public dump."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from apps.stats.tests.sqlite_parity import open_dump
from apps.stats.tests.test_sqlite_converter import DUMP, DumpTestCase
from scripts import sqlite_package


class PackageTests(DumpTestCase):
    """Exercise staging, verification and repeat runs without a scheduler."""

    def setUp(self):
        """Keep the input and local releases separate."""
        super().setUp()
        clock = self.enterContext(patch.object(sqlite_package, 'datetime'))
        clock.now.return_value = datetime(2026, 12, 14, tzinfo=UTC)
        self.today = clock.now.return_value.date()
        self.output = self.source.parent / 'staging'
        self.output.mkdir()
        self.release = self.output / '2026-10-16'
        self.archive = self.release / 'current_sqlite.zip'
        self.manifest = self.release / 'manifest.json'

    def test_package(self):
        """Force ZIP64 and check extracted bytes and the separate receipt."""
        original = self.source.read_bytes()
        with patch('zipfile.ZIP64_LIMIT', 500):
            path, built = sqlite_package.run(self.source, self.output)
        self.assertTrue(built)
        self.assertEqual(path, self.archive)
        self.assertEqual(self.source.read_bytes(), original)
        self.assertCountEqual(self.output.iterdir(), [self.release])
        self.assertCountEqual(self.release.iterdir(),
                              [self.archive, self.manifest])
        with ZipFile(path) as archive:
            self.assertEqual(archive.namelist(), ['2026-10-16.db'])
            info, = archive.infolist()
            self.assertEqual(info.compress_type, ZIP_DEFLATED)
            self.assertGreaterEqual(info.extract_version, 45)
            data = archive.read(info)
        self.target.write_bytes(data)
        with open_dump(self.target) as db:
            self.assertEqual(db.execute(
                'SELECT title FROM gcd_story WHERE id = 1'
            ).fetchone(), ('Astérix',))
        receipt = json.loads(self.manifest.read_text())
        self.assertEqual(receipt['snapshot'], '2026-10-16')
        self.assertEqual(receipt['mysql_sha256'], sha256(original).hexdigest())
        self.assertEqual(receipt['sqlite_sha256'], sha256(data).hexdigest())
        self.assertEqual(receipt['zip_sha256'],
                         sha256(path.read_bytes()).hexdigest())

    def test_repeat(self):
        """Skip only a verified repeat, never replace a same-date release."""
        sqlite_package.run(self.source, self.output)
        original = self.archive.read_bytes()
        with patch.object(sqlite_package, 'convert') as convert:
            self.assertEqual(sqlite_package.run(self.source, self.output),
                             (self.archive, False))
            self.write_dump(DUMP.replace('Astérix', 'Updated'))
            with self.assertRaises(ValueError):
                sqlite_package.run(self.source, self.output)
            convert.assert_not_called()
        self.assertEqual(self.archive.read_bytes(), original)

    def test_corrupt_output(self):
        """An incomplete or changed package must not be reported as fresh."""
        sqlite_package.run(self.source, self.output)
        self.archive.write_bytes(b'broken')
        with self.assertRaises(ValueError):
            sqlite_package.run(self.source, self.output)
        self.assertEqual(self.archive.read_bytes(), b'broken')

    def test_wrong_member_hash(self):
        """A matching ZIP hash alone does not verify the packaged DB."""
        sqlite_package.run(self.source, self.output)
        receipt = json.loads(self.manifest.read_text())
        receipt['sqlite_sha256'] = '0' * 64
        self.manifest.write_text(json.dumps(receipt))
        with self.assertRaisesRegex(ValueError, 'readback'):
            sqlite_package.run(self.source, self.output)

    def test_dates(self):
        """Require a real root-level date; never use the file mtime."""
        today = self.today
        for name in ('../2026-12-01.sql', '20260201.sql', '2026-02-30.sql',
                     'current.sql', f'{today + timedelta(days=1)}.sql',
                     f'{today - timedelta(days=8)}.sql'):
            with self.subTest(member=name), self.assertRaises(ValueError):
                self.write_dump(DUMP, name)
                sqlite_package.run(self.source, self.output, max_age_days=7)
        self.assertEqual(list(self.output.iterdir()), [])
        day = today - timedelta(days=7)
        self.write_dump(DUMP, f'{day}.sql')
        path, built = sqlite_package.run(self.source, self.output,
                                         max_age_days=7)
        self.assertTrue(built)
        self.assertEqual(path.parent.name, str(day))

    def test_changed_source(self):
        """A replacement mid-conversion cannot publish a stale result."""
        convert = sqlite_package.convert

        def swap(source, target):
            self.write_dump(DUMP.replace('Astérix', 'Updated'))
            return convert(source, target)

        with patch.object(sqlite_package, 'convert', swap):
            with self.assertRaisesRegex(ValueError, 'source changed'):
                sqlite_package.run(self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_source_rotation(self):
        """Catch a new file at the source path during the final hash."""
        digest = sqlite_package._sha256

        def rotate(path):
            result = digest(path)
            if path == self.source:
                replacement = path.with_suffix('.new')
                replacement.write_bytes(b'next snapshot')
                replacement.replace(path)
            return result

        with patch.object(sqlite_package, '_sha256', rotate):
            with self.assertRaisesRegex(ValueError, 'source changed'):
                sqlite_package.run(self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_verification_failure(self):
        """Do not expose the archive if ZIP readback fails."""
        with patch.object(sqlite_package, '_verify', side_effect=ValueError):
            with self.assertRaises(ValueError):
                sqlite_package.run(self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [])

    def test_overlap(self):
        """A second invocation must leave the active job alone."""
        lock = self.output / '.sqlite-package.lock'
        lock.mkdir()
        with self.assertRaises(FileExistsError):
            sqlite_package.run(self.source, self.output)
        self.assertEqual(list(self.output.iterdir()), [lock])
