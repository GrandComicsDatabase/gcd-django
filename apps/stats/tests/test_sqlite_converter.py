"""Test offline conversion of a small, already filtered MySQL download."""

import io
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from apps.stats.tests.sqlite_parity import catalog_schema, open_dump
from scripts import sqlite_export

DUMP = r"""-- MySQL dump 10.13  Distrib 8.0
/*!50503 SET NAMES utf8mb4 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
DROP TABLE IF EXISTS `gcd_story`;
CREATE TABLE `gcd_story` (
  `id` int NOT NULL AUTO_INCREMENT,
  `title` varchar(255) NOT NULL DEFAULT '',
  `page_count` decimal(10,3) DEFAULT NULL,
  `deleted` tinyint(1) NOT NULL DEFAULT '0',
  PRIMARY KEY (`id`),
  UNIQUE KEY `story_title` (`title`),
  KEY `title` (`title`(50))
) ENGINE=InnoDB AUTO_INCREMENT=5 DEFAULT CHARSET=utf8mb3;
LOCK TABLES `gcd_story` WRITE;
/*!40000 ALTER TABLE `gcd_story` DISABLE KEYS */;
INSERT INTO `gcd_story` VALUES (1,'Astérix',7.700,0),(3,'O\'Brien',NULL,0);
INSERT INTO `gcd_story` VALUES (4,'',1.000,1);
/*!40000 ALTER TABLE `gcd_story` ENABLE KEYS */;
UNLOCK TABLES;
-- Dump completed on 2026-10-16 23:58:16
-- MySQL dump 10.13  Distrib 8.0
/*!50503 SET NAMES utf8mb4 */;
/*!40101 SET @OLD_SQL_MODE=@@SQL_MODE, SQL_MODE='NO_AUTO_VALUE_ON_ZERO' */;
CREATE TABLE `gcd_biblio_entry` (
  `story_ptr_id` int NOT NULL,
  PRIMARY KEY (`story_ptr_id`),
  CONSTRAINT `fk` FOREIGN KEY (`story_ptr_id`) REFERENCES `gcd_story` (`id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb3;
LOCK TABLES `gcd_biblio_entry` WRITE;
INSERT INTO `gcd_biblio_entry` VALUES (1),(9);
UNLOCK TABLES;
-- Dump completed on 2026-10-16 23:59:31
"""
EMPTY_BIBLIO = DUMP.replace(
    'INSERT INTO `gcd_biblio_entry` VALUES (1),(9);', ''
)


class DumpTestCase(unittest.TestCase):
    """Use a private two-table test schema, never the live database."""

    def setUp(self):
        """Write a disposable input ZIP and approve only its schema."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / 'public.zip'
        self.target = Path(directory.name) / 'candidate.db'
        self.write_dump(DUMP)
        self.enterContext(patch.object(sqlite_export, 'SUPPORTED_SCHEMAS', {
            'd1b9c573a3169f507d4b728f00d3da710009c8d523b789616654cc53cc05f8c4',
            'd6b3b2dc133522bc177d34ec2025d0a1bcdb8e092851164e8fedbd554634a03e',
        }))

    def write_dump(self, sql, member='2026-10-16.sql'):
        """Repackage the synthetic archive for each case."""
        with ZipFile(self.source, 'w') as archive:
            archive.writestr(member, sql)


class ConverterTests(DumpTestCase):
    """Exercise the standalone database builder."""

    def test_conversion(self):
        """Preserve source rows, keys, indexes and even existing orphans."""
        original = self.source.read_bytes()
        self.assertEqual(sqlite_export.convert(self.source, self.target), 5)
        self.assertEqual(original, self.source.read_bytes())
        with open_dump(self.target) as db:
            tables = catalog_schema(db)
            self.assertEqual(set(tables), {'gcd_story', 'gcd_biblio_entry'})
            self.assertTrue(tables['gcd_story']['autoincrement'])
            self.assertEqual(tables['gcd_biblio_entry']['primary key'],
                             'story_ptr_id')
            self.assertIn('idx_gcd_story_title',
                          tables['gcd_story']['indexes'])
            self.assertEqual(db.execute(
                'SELECT * FROM gcd_story ORDER BY id'
            ).fetchall(), [(1, 'Astérix', 7.7, 0), (3, "O'Brien", None, 0),
                           (4, '', 1, 1)])
            self.assertEqual(db.execute(
                'PRAGMA foreign_key_check'
            ).fetchall(), [('gcd_biblio_entry', 9, 'gcd_story', 0)])
        with closing(sqlite3.connect(self.target)) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO gcd_story(title) VALUES ('Astérix')")

    def test_empty_table(self):
        """Keep a complete table even when mysqldump emitted no INSERT."""
        self.write_dump(EMPTY_BIBLIO)
        self.assertEqual(sqlite_export.convert(self.source, self.target), 3)
        with open_dump(self.target) as db:
            self.assertEqual(db.execute(
                'SELECT story_ptr_id FROM gcd_biblio_entry'
            ).fetchall(), [])

    def test_empty_table_header(self):
        """Require encoding and SQL mode even without INSERT statements."""
        start = EMPTY_BIBLIO.rindex('-- MySQL dump')
        headers = ('/*!50503 SET NAMES', '/*!40101 SET @OLD_SQL_MODE')
        for case, directive in enumerate(headers):
            with self.subTest(directive=directive):
                target = self.target.with_name(f'candidate-{case}.db')
                self.write_dump(EMPTY_BIBLIO[:start] + '\n'.join(
                    line for line in EMPTY_BIBLIO[start:].splitlines()
                    if not line.startswith(directive)
                ))
                with self.assertRaisesRegex(ValueError, 'Missing mysqldump'):
                    sqlite_export.convert(self.source, target)
                self.assertFalse(target.exists())

    def test_empty_core_table(self):
        """Still require a populated catalog before publishing the file."""
        self.write_dump('\n'.join(
            line for line in DUMP.splitlines()
            if not line.startswith('INSERT INTO `gcd_story`')
        ))
        with self.assertRaisesRegex(ValueError, 'Empty core table: gcd_story'):
            sqlite_export.convert(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_download_text(self):
        """Store both download conventions together in the same field."""
        self.write_dump(DUMP.replace('Astérix', r'Astérix\r\n\Z\rFin\r\n'))
        sqlite_export.convert(self.source, self.target)
        with open_dump(self.target) as db:
            self.assertEqual(db.execute(
                'SELECT title FROM gcd_story WHERE id = 1'
            ).fetchone(), ('Astérix\n\\Z\rFin\n',))

    def test_second_schema(self):
        """Keep timestamp precision and composite key order in a new schema."""
        timestamp = '2026-12-01 00:00:01.123456'
        sql = DUMP.replace(
            '  PRIMARY KEY (`id`),',
            '  `modified` datetime(6) NOT NULL,\n'
            '  PRIMARY KEY (`id`),\n'
            '  KEY `updated` (`deleted`,`modified`,`id`),'
        )
        for ending in ('7.700,0)', 'NULL,0)', '1.000,1)'):
            sql = sql.replace(ending, f"{ending[:-1]},'{timestamp}')")
        self.write_dump(sql)
        sqlite_export.convert(self.source, self.target)
        with open_dump(self.target) as db:
            self.assertEqual(db.execute(
                'SELECT modified FROM gcd_story WHERE id = 1'
            ).fetchone(), (timestamp,))
            keys = db.execute('PRAGMA index_info(idx_gcd_story_updated)')
            self.assertEqual([key[2] for key in keys],
                             ['deleted', 'modified', 'id'])

    def test_fail_closed(self):
        """A bad input must never leave a partial result."""
        for case, (before, after) in enumerate([
            ('`title` varchar', '`private` varchar'),
            ('`title`(50)', '`title`(32)'),
            ('(1),(9);', '(1),(1);'),
            ('(1),(9);', '(1),(9,2);'),
            ('(1),(9);', '(1),(NULL);'),
            ('SET NAMES utf8mb4', 'SET NAMES latin1'),
            ('/*!50503 SET NAMES utf8mb4 */;',
             "/*!40101 SET SQL_MODE='NO_BACKSLASH_ESCAPES' */;"),
            ('(1),(9);', '(1); DELETE FROM gcd_story;'),
            ('INSERT INTO `gcd_biblio_entry` VALUES (1),(9);\nUNLOCK TABLES;',
             ''),
            ('LOCK TABLES `gcd_biblio_entry` WRITE;\n'
             'INSERT INTO `gcd_biblio_entry` VALUES (1),(9);\nUNLOCK TABLES;',
             ''),
            ('INTO `gcd_biblio_entry`', 'INTO `private`'),
            ('UNLOCK TABLES;', 'UPDATE gcd_story SET deleted=0;'),
            ('-- Dump completed on 2026-10-16 23:59:31', ''),
        ]):
            with self.subTest(after=after):
                self.target = self.source.with_name(f'candidate-{case}.db')
                self.write_dump(DUMP.replace(before, after))
                with self.assertRaises((ValueError, sqlite3.IntegrityError)):
                    sqlite_export.convert(self.source, self.target)
                self.assertEqual(list(self.source.parent.iterdir()),
                                 [self.source])

    def test_no_overwrite(self):
        """Only accept a new destination without SQLite sidecars."""
        for suffix in ('', '-wal', '-shm', '-journal'):
            with self.subTest(suffix=suffix):
                existing = Path(str(self.target) + suffix)
                existing.write_bytes(b'keep me')
                with self.assertRaises(FileExistsError):
                    sqlite_export.convert(self.source, self.target)
                self.assertEqual(existing.read_bytes(), b'keep me')
                existing.unlink()

    def test_single_member(self):
        """A second ZIP member must not be ignored or extracted."""
        with ZipFile(self.source, 'a') as archive:
            archive.writestr('second.sql', DUMP)
        with self.assertRaises(ValueError):
            sqlite_export.convert(self.source, self.target)
        self.assertFalse(self.target.exists())

    def test_cli_reports_unusable_input(self):
        """Report a bad download without a traceback or raw SQL."""
        self.source.write_bytes(b'not SQL, not a ZIP')
        errors = io.StringIO()
        argv = ['sqlite_export', str(self.source), str(self.target)]
        with patch.object(sys, 'argv', argv), redirect_stderr(errors):
            with self.assertRaises(SystemExit) as error:
                sqlite_export.main()
        self.assertNotEqual(error.exception.code, 0)
        self.assertIn('Cannot convert', errors.getvalue())
        self.assertNotIn('not SQL', errors.getvalue())
        self.assertFalse(self.target.exists())
