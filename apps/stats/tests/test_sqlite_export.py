"""Offline checks for the SQLite download. No Django database required."""

import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from hashlib import file_digest
from pathlib import Path
from typing import NamedTuple

from apps.stats.tests.sqlite_parity import catalog_schema, compare, open_dump


class Release(NamedTuple):
    """Measurements of one uncompressed reference, not export defaults."""

    date: str
    columns: int
    indexes: int
    rows: int
    missing_parents: int


RELEASES = {
    '4d4befaa2218afa1639b6c8b75b629beae7d10f400a1af4bbb29cfa86dc6874a':
        Release('2026-11-15', 682, 353, 30_865_984, 12_432),
    '5b8fd599478a8f9226d2dd883ccba371180d47a846a57d38e815d50daee445bd':
        Release('2026-12-01', 684, 364, 31_042_844, 12_498),
}


class DownloadTests(unittest.TestCase):
    """Verify a dated reference and, when supplied, its new export."""

    @classmethod
    def setUpClass(cls):
        """Pin the local reference independently of its filename."""
        reference = os.environ.get('GCD_SQLITE_REFERENCE')
        cls.candidate = os.environ.get('GCD_SQLITE_CANDIDATE')
        if not reference:
            if cls.candidate:
                raise ValueError('Set GCD_SQLITE_REFERENCE with a candidate')
            raise unittest.SkipTest('Set GCD_SQLITE_REFERENCE to a .db file')
        cls.reference = Path(reference)
        with cls.reference.open('rb') as source:
            digest = file_digest(source, 'sha256').hexdigest()
        if digest not in RELEASES:
            raise ValueError(f'Unrecognized SQLite reference: {digest}')
        cls.release = RELEASES[digest]

    def test_reference(self):
        """Measure the whole reference, including known missing parents."""
        with open_dump(self.reference) as db:
            self.assertEqual(db.execute('PRAGMA quick_check').fetchall(),
                             [('ok',)])
            tables = catalog_schema(db)
            self.assertEqual(len(tables), 79)
            for key, expected in [('columns', self.release.columns),
                                  ('indexes', self.release.indexes),
                                  ('foreign keys', 120)]:
                self.assertEqual(sum(len(t[key]) for t in tables.values()),
                                 expected, f'{self.release.date} {key}')
            rows = sum(
                db.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
                for name in tables
            )
            self.assertEqual(rows, self.release.rows)
            missing, = db.execute(
                'SELECT count(*) FROM pragma_foreign_key_check'
            ).fetchone()
            self.assertEqual(missing, self.release.missing_parents)

    def test_catalog_queries(self):
        """Exercise relationships and values as a read-only client."""
        with open_dump(self.reference) as db:
            self.check_catalog(db)

    def test_candidate(self):
        """Require an independent export of the exact same source snapshot."""
        if not self.candidate:
            self.skipTest('No GCD_SQLITE_CANDIDATE to compare')
        candidate = Path(self.candidate)
        compare(self.reference, candidate)
        with open_dump(candidate) as db:
            self.check_catalog(db)

    def check_catalog(self, db):
        """Check both historical snapshots using stable example IDs."""
        self.assertEqual(db.execute("""
            SELECT s.name, s.year_began, p.name, l.code, i.number,
                   i.title, i.key_date, i.on_sale_date, i.variant_of_id
            FROM gcd_issue i
            JOIN gcd_series s ON s.id = i.series_id
            JOIN gcd_publisher p ON p.id = s.publisher_id
            JOIN stddata_language l ON l.id = s.language_id
            WHERE i.id = 724 AND s.id = 141 AND NOT i.deleted
        """).fetchone(), ('Batman', 1940, 'DC', 'en', '1', '',
                          '1940-04-00', '1940-04-25', None))
        self.assertEqual(db.execute("""
            SELECT i.number, i.on_sale_date, i.page_count, b.id
            FROM gcd_issue i LEFT JOIN gcd_issue b ON b.id = i.variant_of_id
            WHERE i.id IN (1, 100000, 2052935) ORDER BY i.id
        """).fetchall(), [('[nn]', '1866-12', 96, None),
                          ('13/1995', '', None, None),
                          ('713', '', 36, 869457)])
        self.assertEqual(db.execute("""
            SELECT name FROM gcd_series WHERE id = 16576
        """).fetchone(), ('Astérix',))
        self.assertEqual(db.execute("""
            SELECT page_count, typeof(page_count) FROM gcd_story WHERE id = 61
        """).fetchone(), (7.7, 'real'))
        self.assertEqual(db.execute("""
            SELECT id FROM gcd_story WHERE issue_id = 724 AND NOT deleted
            ORDER BY sequence_number, id LIMIT 3
        """).fetchall(), [(12280,), (833690,), (12281,)])
        self.assertEqual(db.execute("""
            SELECT sc.story_id, n.id, n.creator_id, t.name, sc.credit_name
            FROM gcd_story_credit sc
            JOIN gcd_creator_name_detail n ON n.id = sc.creator_id
            JOIN gcd_credit_type t ON t.id = sc.credit_type_id
            WHERE sc.id IN (1033890, 3404028) ORDER BY sc.id
        """).fetchall(), [(12280, 6357, 6357, 'inks', 'backgrounds'),
                          (12280, 74818, 46149, 'colors', '')])
        self.assertEqual(db.execute("""
            SELECT credit_name, is_credited FROM gcd_issue_credit
            WHERE id = 78400 AND issue_id = 724
        """).fetchone(), ('uncredited', 0))
        self.assertEqual(db.execute("""
            SELECT count(*) FROM gcd_story_story_arc a
            JOIN gcd_story s ON s.id = a.story_id
            WHERE s.issue_id = 2333143 AND a.storyarc_id = 1
        """).fetchone(), (14,))
        self.assertEqual(db.execute("""
            SELECT a.id, b.id FROM gcd_reprint r
            JOIN gcd_story a ON a.id = r.origin_id
            JOIN gcd_story b ON b.id = r.target_id
            WHERE r.id = 1 AND a.issue_id = r.origin_issue_id
              AND b.issue_id = r.target_issue_id
        """).fetchone(), (209149, 902285))
        self.assertEqual(db.execute("""
            SELECT t.id, c.app_label, c.model, x.object_id
            FROM taggit_taggeditem x
            JOIN taggit_tag t ON t.id = x.tag_id
            JOIN django_content_type c ON c.id = x.content_type_id
            WHERE x.id = 14
        """).fetchone(), (14, 'gcd', 'issue', 941042))


class ParityTests(unittest.TestCase):
    """Exercise the comparator without a download or a running service."""

    def setUp(self):
        """Make independent catalogs with different physical layouts."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.reference = Path(directory.name) / 'source #1.db'
        self.candidate = Path(directory.name) / 'candidate.db'
        for path, size in [(self.reference, 4096), (self.candidate, 8192)]:
            with closing(sqlite3.connect(path)) as db:
                db.executescript(f"""
                    PRAGMA page_size = {size};
                    CREATE TABLE story (id INTEGER PRIMARY KEY);
                    CREATE TABLE link (
                        story_ptr_id INTEGER PRIMARY KEY REFERENCES story(id),
                        name TEXT, pages, UNIQUE (name, pages)
                    );
                    CREATE INDEX by_pages ON link(pages, name);
                    INSERT INTO story VALUES (1), (2);
                    INSERT INTO link VALUES
                        (1, 'Astérix', 7.7), (2, '', 1), (9, NULL, NULL);
                """)

    def test_same_data(self):
        """An existing missing parent is not a new export discrepancy."""
        compare(self.reference, self.candidate)

    def test_reject_drift(self):
        """Counts alone cannot detect changed values or relationships."""
        for sql, location in [
            ('CREATE TABLE private_data (id INTEGER PRIMARY KEY)', 'table'),
            ('CREATE VIEW extra AS SELECT * FROM link', 'view'),
            ('ALTER TABLE link ADD COLUMN notes TEXT', 'link'),
            ('DROP INDEX by_pages; CREATE INDEX by_pages ON link(name)',
             'link'),
            ('DELETE FROM link WHERE story_ptr_id = 9', 'link'),
            ('INSERT INTO link VALUES (10, NULL, NULL)', 'link'),
            ("UPDATE link SET name = NULL WHERE name = ''", 'link'),
            ("UPDATE link SET name = 'Asterix' WHERE story_ptr_id = 1",
             'link'),
            ('UPDATE link SET pages = 1.0 WHERE story_ptr_id = 2', 'link'),
            ('UPDATE link SET story_ptr_id = 10 WHERE story_ptr_id = 9',
             'link'),
        ]:
            with self.subTest(sql=sql):
                with open_dump(self.reference) as source, closing(
                    sqlite3.connect(self.candidate)
                ) as db:
                    source.backup(db)
                    db.executescript(sql)
                with self.assertRaisesRegex(AssertionError, location):
                    compare(self.reference, self.candidate)

    def test_unindexed_collation(self):
        """A different text comparison can change searches with equal rows."""
        for path, clause in [(self.reference, ''),
                             (self.candidate, 'COLLATE NOCASE')]:
            with closing(sqlite3.connect(path)) as db:
                db.execute(f'ALTER TABLE story ADD title TEXT {clause}')
        with self.assertRaisesRegex(AssertionError, 'story'):
            compare(self.reference, self.candidate)

    def test_foreign_key_action(self):
        """Reject changed link semantics even when there are no mismatches."""
        for path, clause in [(self.reference, ''),
                             (self.candidate, 'ON DELETE CASCADE')]:
            with closing(sqlite3.connect(path)) as db:
                db.execute(f'ALTER TABLE link ADD parent INTEGER '
                           f'REFERENCES story(id) {clause}')
        with self.assertRaisesRegex(AssertionError, 'foreign keys'):
            compare(self.reference, self.candidate)

    def test_offline_inputs_only(self):
        """Never create missing inputs or validate a live or aliased file."""
        with open_dump(self.reference) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM story')
        with self.assertRaises(FileNotFoundError):
            with open_dump(self.reference.with_name('absent.db')):
                self.fail()
        with self.assertRaisesRegex(ValueError, 'same file'):
            compare(self.reference, self.reference)
        for suffix in ('-wal', '-shm', '-journal'):
            sidecar = Path(str(self.candidate) + suffix)
            sidecar.touch()
            with self.assertRaisesRegex(ValueError, 'sidecar'):
                compare(self.reference, self.candidate)
            sidecar.unlink()
