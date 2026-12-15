"""Check the literal syntax used in the public MySQL dump."""

import sqlite3
import unittest
from contextlib import closing

from scripts.sqlite_values import rows


class ValuesTests(unittest.TestCase):
    """Read extended INSERT rows as SQLite parameters."""

    def test_values(self):
        """Preserve text and NULL while letting SQLite apply affinity."""
        values = (
            r"(1,'Astérix',NULL,3.000),(-2,'a)\'b','NULL',-7.70),"
            r"(3,'漫画, (🦊); SELECT 1;','',0);"
        )
        with closing(sqlite3.connect(':memory:')) as db:
            db.execute('CREATE TABLE t (id INT, a TEXT, b TEXT, n NUMERIC)')
            db.executemany('INSERT INTO t VALUES (?,?,?,?)', rows(values, 4))
            self.assertEqual(db.execute('SELECT * FROM t').fetchall(), [
                (1, 'Astérix', None, 3),
                (-2, "a)'b", 'NULL', -7.7),
                (3, '漫画, (🦊); SELECT 1;', '', 0),
            ])

    def test_escapes(self):
        """Decode escapes once, including an escaped literal backslash."""
        values = r"""(1,'\"\'\\','\n\r\Z\0\b\t','\\n\\0\\');"""
        self.assertEqual(list(rows(values, 4)), [
            ('1', '"\'\\', '\n\r\\Z\0\b\t', '\\n\\0\\'),
        ])

    def test_line_endings(self):
        """Fold CRLF pairs only, not lone CR or literal escape sequences."""
        values = (
            r"(1,'a\r\n\r\nb\rc\nd'),(2,'\\r\\n'),(3,'\\r\n\r\\n'),"
            r"(4,'\r\r\n'),(5,'\\\r\n');"
        )
        self.assertEqual(list(rows(values, 2)), [
            ('1', 'a\n\nb\rc\nd'),
            ('2', r'\r\n'),
            ('3', '\\r\n\r\\n'),
            ('4', '\r\n'),
            ('5', '\\\n'),
        ])

    def test_backslash_z(self):
        """Match the download without interpreting an escaped slash twice."""
        values = r"(1,'\Z'),(2,'\\Z'),(3,'\\\Z');"
        self.assertEqual(list(rows(values, 2)), [
            ('1', r'\Z'), ('2', r'\Z'), ('3', r'\\Z'),
        ])

    def test_streaming(self):
        """Return complete rows without reading ahead to a broken row."""
        it = rows("(1,'ok'),(2,'private'); -- junk", 2)
        self.assertEqual(next(it), ('1', 'ok'))
        with self.assertRaises(ValueError):
            next(it)

    def test_malformed(self):
        """Reject unsupported data without including it in errors."""
        with self.assertRaises(ValueError):
            list(rows('();', 0))
        for values in (
            '', ';', '(1);', '(1,2,3);', '(1,);', '(,2);', '(1,2)',
            '(NULL,2);', "('1',2);", '(1.1,2);',
            '(1,2),', '(1,2),;', '(1,2),(3);', '(1,2);(3,4);',
            '(1,2); -- private', '(1,2);\n', 'junk(1,2);', '(1,2+3);',
            '(1,123.);', '(1,0x12);', '(1,２);', '(1,now());',
            '(1,"private");', "(1,'private);", r"(1,'private\q');",
            r"(1,'private\');", "(1,'private\ntext');", "(1,'private\0');",
        ):
            with self.subTest(values=values):
                with self.assertRaises(ValueError) as error:
                    list(rows(values, 2))
                self.assertNotIn('private', str(error.exception))
