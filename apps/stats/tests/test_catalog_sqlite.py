"""Check the private SQLite writer without requiring a MySQL server."""

import sqlite3
import unittest
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from apps.stats.tests.sqlite_parity import catalog_schema, open_dump
from scripts.catalog_export.reader import TABLES
from scripts.catalog_export.sqlite import build_sqlite


def _source(send):
    counts = dict.fromkeys((table.name for table in TABLES), 0)
    send('gcd_biblio_entry', [(7, None, 0, 'a\r\nb\rc\x1a', r'\n\Z')])
    counts['gcd_biblio_entry'] = 1
    send(
        'gcd_creator_signature',
        [
            (
                9,
                datetime(2026, 1, 1),
                datetime(2026, 1, 1, 0, 0, 0, 120000),
                1,
                'Astérix 📚',
                'a\0b',
                0,
                99,
            ),
        ],
    )
    counts['gcd_creator_signature'] = 1
    return counts


class SQLiteWriterTests(unittest.TestCase):
    """Exercise staging, typed storage, empty tables and error paths."""

    def setUp(self):
        """Give every candidate a private empty directory."""
        self.directory = self.enterContext(TemporaryDirectory())
        self.path = Path(self.directory) / 'catalog.db'

    def test_schema_and_values(self):
        """Match December metadata without relying on nonempty tables."""
        counts = build_sqlite(self.path, _source)
        self.assertEqual(sum(counts.values()), 2)
        self.assertEqual(self.path.stat().st_mode & 0o077, 0)
        with open_dump(self.path) as db:
            schema = catalog_schema(db)
            self.assertEqual(set(schema), set(counts))
            self.assertEqual(len(schema), 79)
            for key, total in [
                ('columns', 684),
                ('indexes', 364),
                ('foreign keys', 120),
            ]:
                self.assertEqual(
                    sum(len(t[key]) for t in schema.values()), total
                )
            self.assertEqual(
                db.execute('SELECT * FROM gcd_biblio_entry').fetchone(),
                (7, None, 0, 'a\nb\rc\\Z', r'\n\Z'),
            )
            self.assertEqual(
                db.execute('SELECT * FROM gcd_creator_signature').fetchone(),
                (
                    9,
                    '2026-01-01 00:00:00.000000',
                    '2026-01-01 00:00:00.120000',
                    1,
                    'Astérix 📚',
                    'a\0b',
                    0,
                    99,
                ),
            )
            self.assertEqual(
                len(db.execute('PRAGMA foreign_key_check').fetchall()), 2
            )

    def test_no_replacement(self):
        """Never even start the reader when a file or sidecar exists."""
        read = Mock()
        for suffix in ('', '-wal', '-shm', '-journal'):
            with self.subTest(suffix=suffix):
                path = Path(str(self.path) + suffix)
                path.touch()
                with self.assertRaises(FileExistsError):
                    build_sqlite(self.path, read)
                read.assert_not_called()
                path.unlink()

    def test_failure_leaves_no_candidate(self):
        """Discard partial rows on source, receipt or SQLite failure."""

        def lost_connection(send):
            _source(send)
            raise ConnectionError('source stopped')

        def partial(send):
            counts = _source(send)
            counts.pop('gcd_story')
            return counts

        def miscount(send):
            counts = _source(send)
            counts['gcd_biblio_entry'] = 0
            return counts

        def duplicate_key(send):
            _source(send)
            return _source(send)

        for reader, error in [
            (lost_connection, ConnectionError),
            (partial, ValueError),
            (miscount, ValueError),
            (duplicate_key, sqlite3.IntegrityError),
        ]:
            with self.subTest(reader=reader.__name__):
                with self.assertRaises(error):
                    build_sqlite(self.path, reader)
                self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_native_type_errors(self):
        """Reject silent key assignment, driver coercion and data loss."""
        for row in [
            (None, None, 1, 'a', 'b'),
            ('10', None, 1, 'a', 'b'),
            (9, None, 1, b'bytes', 'b'),
            (9, None, 1, None, 'b'),
            (9, Decimal('1.2'), 1, 'a', 'b'),
            (9, 2, 1, 'incomplete'),
        ]:
            with self.subTest(row=row):

                def invalid(send, row=row):
                    send('gcd_biblio_entry', [row])
                    self.fail('Invalid row accepted')

                with self.assertRaises(ValueError):
                    build_sqlite(self.path, invalid)
                self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_unrecognized_schema(self):
        """Never run edited SQLite definitions without explicit review."""
        read = Mock()
        with patch('pathlib.Path.read_text', return_value='{}'):
            with self.assertRaisesRegex(ValueError, 'schema'):
                build_sqlite(self.path, read)
        read.assert_not_called()
        self.assertFalse(self.path.exists())
