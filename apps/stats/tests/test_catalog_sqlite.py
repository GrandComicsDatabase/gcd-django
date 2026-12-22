"""Check the private SQLite writer without requiring a MySQL server."""

import sqlite3
import unittest
from contextlib import closing
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from apps.stats.tests.sqlite_parity import catalog_schema, open_dump
from scripts.catalog_export.reader import TABLES
from scripts.catalog_export.sqlite import _write, build_sqlite, declarations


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


def _native_row(name, key, **overrides):
    table = next(t for t in TABLES if t.name == name)
    fields = {'id': key}
    for field in table.columns[1:]:
        if field.nullable:
            value = None
        elif field.mysql_type.startswith('datetime'):
            value = datetime(2001, 1, 1)
        elif field.mysql_type.startswith(('varchar', 'longtext')):
            value = ''
        else:
            value = 0
        fields[field.name] = value
    assert overrides.keys() <= fields.keys()
    fields.update(overrides)
    return tuple(fields.values())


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

    def test_bounded_multi_row_inserts(self):
        """Split at the bind limit and preserve singleton output exactly."""
        stamp = datetime(2001, 2, 3, 4, 5, 6)
        rows = [
            (i, f"Name '{i}'", stamp, 0, stamp, 'a\r\nb\x1a')
            for i in range(1, 12)
        ]

        def read(send, size=11):
            counts = _source(send)
            for offset in range(0, len(rows), size):
                send('gcd_award', rows[offset : offset + size])
            counts['gcd_award'] = len(rows)
            return counts

        statements = []
        with closing(sqlite3.connect(self.path)) as db:
            # Six columns per award: three full groups and a tail.
            db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 19)
            db.set_trace_callback(statements.append)
            _write(db, declarations(), read)
        inserts = [
            sql
            for sql in statements
            if sql.startswith('INSERT INTO "gcd_award"')
        ]
        self.assertEqual(len(inserts), 4)
        reference = self.path.with_name('single.db')
        build_sqlite(reference, lambda send: read(send, size=1))
        self.assertEqual(self.path.read_bytes(), reference.read_bytes())

    def test_story_batch_storage(self):
        """Keep each conversion on its own row and preserve affinity."""
        rows = [
            _native_row(
                'gcd_story',
                key,
                notes=notes,
                page_count=pages,
                modified=datetime(2026, 1, key),
            )
            for key, notes, pages in [
                (1, 'a\r\nb', Decimal('32.000')),
                (2, 'c\x1a', Decimal('7.700')),
                (3, 'Δ', None),
            ]
        ]

        def read(send):
            counts = _source(send)
            send('gcd_story', rows)
            counts['gcd_story'] = len(rows)
            return counts

        build_sqlite(self.path, read)
        with open_dump(self.path) as db:
            stored = db.execute(
                'SELECT id, notes, modified, page_count, typeof(page_count) '
                'FROM gcd_story ORDER BY id'
            ).fetchall()
        self.assertEqual(
            stored,
            [
                (1, 'a\nb', '2026-01-01 00:00:00', 32, 'integer'),
                (2, r'c\Z', '2026-01-02 00:00:00', 7.7, 'real'),
                (3, 'Δ', '2026-01-03 00:00:00', None, 'null'),
            ],
        )

    def test_batch_width_checked_per_row(self):
        """A short row and a long row must not trade values when flattened."""

        def invalid(send):
            send(
                'gcd_biblio_entry',
                [
                    (1, 0, None, 'short'),
                    ('extra', 2, 0, None, 'b', 'c'),
                ],
            )
            self.fail('Malformed batch accepted')

        with self.assertRaises(ValueError):
            build_sqlite(self.path, invalid)
        self.assertEqual(list(self.path.parent.iterdir()), [])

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
            (True, None, 1, 'a', 'b'),
            (10, False, 1, 'a', 'b'),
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

    def test_invalid_values_late_in_batch(self):
        """Reject precision loss, nonfinite pages and invalid later rows."""
        for name, overrides in [
            ('gcd_award', {'created': datetime(2001, 1, 1, microsecond=1)}),
            ('gcd_award', {'modified': datetime(2001, 1, 1, tzinfo=UTC)}),
            ('gcd_creator_signature', {'modified': None}),
            ('gcd_creator', {'whos_who': b'not text'}),
            ('gcd_story', {'page_count': Decimal('NaN')}),
            ('gcd_issue', {'page_count': Decimal('Infinity')}),
            ('gcd_issue', {'page_count': 3.5}),
        ]:
            with self.subTest(table=name, fields=overrides):

                def invalid(send):
                    send(
                        name,
                        [
                            _native_row(name, 1),
                            _native_row(name, 2, **overrides),
                        ],
                    )
                    self.fail('Invalid batch accepted')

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
