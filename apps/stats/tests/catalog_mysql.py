"""Opt-in Docker rehearsal for the MySQL to SQLite export."""

import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from functools import partial
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

import MySQLdb

from apps.stats.tests.catalog_mysql_lab import grant_reader, mysql_lab
from apps.stats.tests.sqlite_parity import catalog_schema, open_dump
from scripts.catalog_export import extract_sqlite
from scripts.catalog_export.mysql import read_snapshot
from scripts.catalog_export.reader import TABLES, SelectionError
from scripts.catalog_export.sqlite import build_sqlite, declarations

# The small fixture is specified in public SQLite values. MySQL will
# return real datetimes and decimals rather than these strings/numbers.
_PUBLIC = {
    'django_content_type': {'app_label': 'gcd', 'model': 'story'},
    'gcd_creator': {'birth_date_id': 1},
    'gcd_creator_signature': {'deleted': 1, 'creator_id': 2},
    'gcd_series_bond': {'reserved': 1},
    'gcd_issue': {
        'number': '001',
        'page_count': 32,
        'on_sale_date': '1961-??',
    },
    'gcd_story': {
        'title': "Astérix's 📚",
        'page_count': 7.7,
        'notes': 'a\nb\rc\0d\\Z',
        'feature': r'\n\Z',
    },
    'stddata_date': {'year': '19??', 'month': '', 'day': ''},
}


def _default(column):
    if column.nullable:
        return None
    if column.name == 'deleted':
        return 0
    if column.mysql_type == 'datetime':
        return '2001-02-03 04:05:06'
    if column.mysql_type == 'datetime(6)':
        return '2001-02-03 04:05:06.000000'
    if column.mysql_type.startswith(('varchar', 'longtext')):
        return 'a'
    return 1


def _row(table, **values):
    return tuple(values.get(c.name, _default(c)) for c in table.columns)


def _seed(admin):
    tables = {table.name: table for table in TABLES}
    expected = {
        name: [_row(table, **_PUBLIC.get(name, {}))]
        for name, table in tables.items()
    }
    expected['django_content_type'].append((2, 'mycomics', 'collection'))
    expected['stddata_date'].append((2, '1980', '', '', 0, 0, 0))
    expected['gcd_story'].append(_row(tables['gcd_story'], id=3, notes=''))
    # MySQL-only rows, deliberately absent from the expected catalog.
    excluded = {
        'gcd_creator': [
            _row(tables['gcd_creator'], id=2, deleted=1, death_date_id=2)
        ],
        'stddata_date': [(3, '1900', '12', '31', 0, 0, 0)],
        'gcd_story': [
            _row(tables['gcd_story'], id=2, deleted=1, title='PRIVATE_STORY')
        ],
        'taggit_taggeditem': [(2, 1, 1, 2)],
    }
    with admin.cursor() as cursor:
        # Simulate cycles and historical orphan links in the fixture only.
        cursor.execute('SET FOREIGN_KEY_CHECKS = 0')
        for name, parts in declarations().items():
            cursor.execute(
                f'CREATE TABLE `{name}` ({", ".join(parts)}) '
                'ENGINE=InnoDB DEFAULT CHARSET=utf8mb4'
            )
        for name, public in expected.items():
            params = ','.join(['%s'] * len(public[0]))
            rows = public + excluded.get(name, [])
            cursor.executemany(f'INSERT INTO `{name}` VALUES ({params})', rows)
        cursor.execute('SET FOREIGN_KEY_CHECKS = 1')
        cursor.execute(
            'UPDATE gcd_story SET notes=%s WHERE id=1', ('a\r\nb\rc\0d\x1a',)
        )
        cursor.execute('CREATE TABLE auth_user (id INT PRIMARY KEY)')
        cursor.execute('INSERT INTO auth_user VALUES (1)')
    return expected


def verify_fixture(path, counts, expected):
    """Compare the small synthetic fixture with all stored values and types."""
    if counts != {k: len(v) for k, v in expected.items()}:
        raise AssertionError('Unexpected public counts')
    with open_dump(path) as db:
        if catalog_schema(db).keys() != expected.keys():
            raise AssertionError('Unexpected public table set')
        for name, values in expected.items():
            rows = db.execute(f'SELECT * FROM "{name}" ORDER BY 1').fetchall()
            if rows != values or any(
                tuple(map(type, row)) != tuple(map(type, original))
                for row, original in zip(rows, values, strict=True)
            ):
                raise AssertionError(f'Unexpected fixture rows in {name}')


class OperatorTests(unittest.TestCase):
    """Exercise the real command only against a fresh disposable server."""

    def test_readonly_replica(self):
        """Reject writable MySQL, then verify all public fields after 0078."""
        with mysql_lab() as (admin, source), TemporaryDirectory() as output:
            expected = _seed(admin)
            grant_reader(admin)
            root = Path(output).resolve()
            with admin.cursor() as cursor:
                cursor.execute(
                    "ALTER TABLE gcd_publisher ADD sort_name VARCHAR(255) "
                    "NOT NULL DEFAULT '', ADD INDEX(sort_name)"
                )
                cursor.execute('SELECT @@server_uuid')
                server = cursor.fetchone()[0]

            def run(*args):
                result = subprocess.run(
                    [
                        sys.executable, '-B', '-m',
                        'scripts.catalog_export.export', str(root),
                        '--approved-replica', '--port', str(source['port']),
                        '--database', source['database'],
                        '--server-uuid', server, *args,
                    ],
                    input=source['password'] + '\n', text=True,
                    capture_output=True, timeout=60,
                )
                return result.returncode, json.loads(result.stdout)

            failed = (1, {'status': 'failed', 'stage': 'build'})
            self.assertEqual(run(), failed)
            self.assertEqual(list(root.iterdir()), [])
            with admin.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO taggit_tag VALUES (3, 'Old', 'old')"
                )
                cursor.execute('SET GLOBAL super_read_only=ON')
            self.assertEqual(run(), failed)
            self.assertEqual(list(root.iterdir()), [])
            with TemporaryDirectory() as private:
                reviews = Path(private).resolve() / 'approved'
                reviews.write_text(sha256(b'[3,"Old","old"]').hexdigest())
                reviews.chmod(0o600)
                code, report = run('--reviewed-unlinked-tags', str(reviews))
            expected['taggit_tag'].append((3, 'Old', 'old'))
            self.assertEqual(code, 0, report)
            day = report['snapshot']
            folder = root / day
            self.assertTrue((root / '.sqlite-selection.json').exists())
            counts = json.loads((folder / 'manifest.json').read_text())['rows']
            with ZipFile(folder / 'current_sqlite.zip') as archive:
                db = Path(archive.extract(day + '.db', root))
            verify_fixture(db, counts, expected)


class CatalogMySQLTests(unittest.TestCase):
    """Run only in a new ephemeral MySQL lab with synthetic records."""

    @classmethod
    def setUpClass(cls):
        """Keep the setup account separate from the restricted reader."""
        cls.admin, cls.options = cls.enterClassContext(mysql_lab())
        cls.expected = _seed(cls.admin)
        grant_reader(cls.admin)

    def setUp(self):
        """Use a fresh destination for each extraction."""
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / 'catalog.db'
        self.read = partial(read_snapshot, batch_size=1, **self.options)
        self.cursor = self.enterContext(self.admin.cursor())

    def assert_released(self):
        """Ensure that no reader session is holding an open snapshot."""
        self.cursor.execute(
            'SELECT COUNT(*) FROM information_schema.processlist '
            'WHERE user=%s',
            (self.options['user'],),
        )
        self.assertEqual(self.cursor.fetchone(), (0,))

    def test_restricted_account(self):
        """Verify that unrelated reads and writes are denied by MySQL."""
        with MySQLdb.connect(**self.options) as db, db.cursor() as cursor:
            for sql in [
                'SELECT id FROM auth_user',
                'UPDATE gcd_story SET title=title WHERE 0',
            ]:
                with self.assertRaises(MySQLdb.OperationalError) as denied:
                    cursor.execute(sql)
                self.assertEqual(denied.exception.args[0], 1142)

    def test_packaged_snapshot(self):
        """Check every row and type in the archive after the reader exits."""
        from scripts import sqlite_package
        from scripts.catalog_export.package import stage_sqlite

        def verify(*args):
            self.assert_released()
            check_archive(*args)

        check_archive = sqlite_package._verify
        self.cursor.execute('SELECT UTC_DATE()')
        start = self.cursor.fetchone()[0]
        with patch.object(
            sqlite_package, '_verify', side_effect=verify
        ) as readback:
            path, built = stage_sqlite(self.path.parent, **self.options)
        readback.assert_called_once()
        self.assertTrue(built)
        self.cursor.execute('SELECT UTC_DATE()')
        end = self.cursor.fetchone()[0]
        self.assertIn(path.parent.name, {str(start), str(end)})
        with ZipFile(path) as archive:
            (member,) = archive.namelist()
            self.assertEqual(member, f'{path.parent.name}.db')
            db = Path(archive.extract(member, self.path.parent))
        receipt = json.loads(path.with_name('manifest.json').read_text())
        self.assert_catalog(db, receipt['rows'])
        self.assert_released()

    def test_concurrent_change(self):
        """Read every row as of snapshot start, then see the next version."""

        def read(send):
            changed = False

            def concurrent(name, rows):
                nonlocal changed
                self.assertEqual(len(rows), 1)
                if not changed:
                    self.assertEqual(name, 'django_content_type')
                    self.cursor.execute(
                        "UPDATE gcd_story SET title='After' WHERE id=1"
                    )
                    self.addCleanup(
                        self.cursor.execute,
                        'UPDATE gcd_story SET title=%s WHERE id=1',
                        (_PUBLIC['gcd_story']['title'],),
                    )
                    changed = True
                send(name, rows)

            counts = self.read(concurrent)
            self.assertTrue(changed)
            self.assert_released()
            return counts

        counts = build_sqlite(self.path, read)
        self.assert_catalog(self.path, counts)

        new = self.path.with_name('next.db')
        self.assertEqual(extract_sqlite(new, **self.options), counts)
        with open_dump(new) as db:
            self.assertEqual(
                db.execute(
                    'SELECT title FROM gcd_story WHERE id=1'
                ).fetchone(),
                ('After',),
            )
        self.assert_released()

    def assert_catalog(self, path, counts):
        """Check all public fixture values against independent expectations."""
        verify_fixture(path, counts, self.expected)

    def test_unexpected_table(self):
        """A correct receipt must not hide extra data in the actual ZIP."""
        counts = extract_sqlite(self.path, **self.options)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('CREATE TABLE auth_user (id INTEGER PRIMARY KEY)')
        with self.assertRaises(AssertionError):
            verify_fixture(self.path, counts, self.expected)

    def test_loopback_only(self):
        """Reject non-lab addresses before trying to open a connection."""
        with patch('MySQLdb.connect') as connect:
            with self.assertRaisesRegex(ValueError, 'loopback'):
                extract_sqlite(self.path, **(self.options | {'host': 'test'}))
            connect.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_private_term(self):
        """Stop before output if a shared term loses its only public use."""
        self.cursor.execute('UPDATE gcd_story SET deleted=1 WHERE id=1')
        self.addCleanup(
            self.cursor.execute, 'UPDATE gcd_story SET deleted=0 WHERE id=1'
        )
        with self.assertRaisesRegex(SelectionError, 'private-only'):
            build_sqlite(self.path, self.read)
        self.assertFalse(self.path.exists())
        self.assert_released()

    def test_new_source_column(self):
        """Stop on drift even when the old projection would still work."""
        self.cursor.execute(
            'ALTER TABLE gcd_publisher ADD COLUMN private_note TEXT'
        )
        self.addCleanup(
            self.cursor.execute,
            'ALTER TABLE gcd_publisher DROP COLUMN private_note',
        )
        with self.assertRaisesRegex(SelectionError, 'gcd_publisher'):
            build_sqlite(self.path, self.read)
        self.assertFalse(self.path.exists())
        self.assert_released()

    def test_interrupted_source(self):
        """Never reconnect or finish a candidate from a broken snapshot."""

        def read(send):
            interrupted = False

            def disconnect(name, rows):
                nonlocal interrupted
                send(name, rows)
                if not interrupted:
                    # Only this lab's sole reader in the disposable server.
                    self.cursor.execute(
                        'SELECT id FROM information_schema.processlist '
                        'WHERE user=%s AND db=%s',
                        (self.options['user'], self.options['database']),
                    )
                    [(session,)] = self.cursor.fetchall()
                    self.cursor.execute('KILL CONNECTION %s', (session,))
                    interrupted = True

            return self.read(disconnect)

        with self.assertRaises(MySQLdb.OperationalError) as lost:
            build_sqlite(self.path, read)
        self.assertIn(lost.exception.args[0], (2006, 2013))
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assert_released()

    def test_interrupted_sink(self):
        """Release MySQL and discard SQLite even with unread rows."""

        def fail(send):
            def abort(name, rows):
                send(name, rows)
                raise OSError('sink failed')

            self.read(abort)

        with self.assertRaisesRegex(OSError, 'sink failed'):
            build_sqlite(self.path, fail)
        self.assertEqual(list(self.path.parent.iterdir()), [])
        self.assert_released()
