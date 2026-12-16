"""Synthetic source-selection tests. No site settings or services needed."""

import sqlite3
import unittest
from collections import Counter
from hashlib import sha256
from pathlib import Path

from scripts.catalog_export.reader import TABLES, SelectionError, read_catalog


class CatalogReaderTests(unittest.TestCase):
    """Run the selection SQL over mixed public/private in-memory records."""

    def setUp(self):
        """Model MySQL column metadata separately from fixture values."""
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_function('DATABASE', 0, lambda: 'fixture')
        self.db.executescript("""
            ATTACH DATABASE ':memory:' AS information_schema;
            CREATE TABLE information_schema.tables (
                table_schema, table_name, table_type, engine
            );
            CREATE TABLE information_schema.columns (
                table_schema, table_name, ordinal_position, column_name,
                column_type, is_nullable, column_key, extra
            );
            CREATE TABLE auth_user (id, password);
            INSERT INTO auth_user VALUES (1, 'PRIVATE_PASSWORD');
            CREATE TABLE mycomics_collection (id, notes);
            INSERT INTO mycomics_collection VALUES (1, 'PRIVATE_NOTE');
            CREATE TABLE gcd_hidden (id, notes);
            INSERT INTO gcd_hidden VALUES (1, 'PRIVATE_TABLE');
        """)
        for table in TABLES:
            fields = ', '.join(f'`{c.name}`' for c in table.columns)
            self.db.execute(f'CREATE TABLE `{table.name}` ({fields})')
            self.db.execute(
                'INSERT INTO information_schema.tables '
                "VALUES ('fixture', ?, 'BASE TABLE', 'InnoDB')",
                (table.name,),
            )
            for position, col in enumerate(table.columns, 1):
                self.db.execute(
                    'INSERT INTO information_schema.columns '
                    "VALUES ('fixture', ?, ?, ?, ?, ?, ?, '')",
                    (
                        table.name,
                        position,
                        col.name,
                        col.mysql_type,
                        'YES' if col.nullable else 'NO',
                        'PRI' if col.primary else '',
                    ),
                )
        self.db.executescript("""
            INSERT INTO gcd_creator (id, deleted, birth_date_id, death_date_id)
                VALUES (1, 0, 10, 11), (2, 1, 11, 12);
            INSERT INTO stddata_date (id, year)
                VALUES (10, '1910'), (11, '1911'), (12, '1912'),
                       (13, 'PRIVATE_DATE');
            INSERT INTO gcd_story (id, deleted, title)
                VALUES (2, 1, 'PRIVATE_STORY'), (1, 0, 'Astérix');
            INSERT INTO gcd_creator_signature (id, deleted, creator_id)
                VALUES (42, 1, 2);
            INSERT INTO gcd_series_bond (id, reserved) VALUES (7, 1);
            INSERT INTO gcd_biblio_entry (story_ptr_id) VALUES (18), (3);
            INSERT INTO gcd_reprint (id, origin_issue_id, target_issue_id)
                VALUES (6, 10, 11);
            INSERT INTO django_content_type (id, app_label, model)
                VALUES (84, 'mycomics', 'collection'), (9, 'gcd', 'story'),
                       (31, 'gcd', 'creator'), (4, 'auth', 'user');
            INSERT INTO taggit_tag VALUES (1, 'shared', 'shared');
            INSERT INTO taggit_taggeditem (id, content_type_id, object_id,
                                           tag_id)
                VALUES (9, 84, 1, 1), (10, 9, 1, 1), (11, 9, 404, 1);
            INSERT INTO gcd_received_award (id, deleted, content_type_id,
                                            object_id)
                VALUES (1, 0, 31, 404), (2, 1, 31, 1), (3, 0, NULL, NULL);
        """)
        self.output = {}

    def collect(self, table, rows):
        """Retain tiny fixtures only, checking the requested batch limit."""
        self.assertEqual(len(rows), 1)
        self.output.setdefault(table, []).extend(rows)

    def test_contract(self):
        """Pin the reviewed table groups and non-standard primary key."""
        # Recheck the script and December declarations before changing
        # this pin. The synthetic source alone cannot detect mapping drift.
        path = Path(__file__).resolve().parents[3] / 'scripts/catalog_export'
        fields = (path / 'columns.csv').read_text(encoding='utf-8')
        self.assertEqual(
            sha256(fields.encode()).hexdigest(),
            '743e96f1ca2e772c788c1f01b5fc11b8672fc25b66f8de81252d72b3e9277d16',
        )
        self.assertEqual(len(TABLES), 79)
        self.assertEqual(sum(len(t.columns) for t in TABLES), 684)
        self.assertEqual(
            Counter(t.rule for t in TABLES),
            {'all': 44, 'active': 33, 'dates': 1, 'tags': 1},
        )
        self.assertEqual(
            [
                (t.name, t.columns[0].name)
                for t in TABLES
                if t.columns[0].name != 'id'
            ],
            [('gcd_biblio_entry', 'story_ptr_id')],
        )

    def test_selection(self):
        """Preserve script exceptions without including private records."""
        self.db.execute("INSERT INTO taggit_tag VALUES (3, 'Café', 'cafe')")
        reviewed = {sha256('[3,"Café","cafe"]'.encode()).hexdigest()}
        self.db.execute('PRAGMA query_only = ON')
        counts = read_catalog(
            self.db.cursor(), self.collect, batch_size=1,
            reviewed_tags=reviewed,
        )
        self.assertEqual(len(counts), 79)
        self.assertEqual(counts['gcd_series'], 0)
        self.assertNotIn('PRIVATE_', repr(self.output))
        self.assertEqual(
            {
                name: [row[0] for row in rows]
                for name, rows in self.output.items()
            },
            {
                'gcd_creator': [1],
                'stddata_date': [10, 11, 12],
                'gcd_story': [1],
                'gcd_creator_signature': [42],
                'gcd_series_bond': [7],
                'gcd_biblio_entry': [3, 18],
                'gcd_reprint': [6],
                'django_content_type': [4, 9, 31, 84],
                'taggit_tag': [1, 3],
                'taggit_taggeditem': [10, 11],
                'gcd_received_award': [1, 3],
            },
        )
        self.assertIn('Astérix', self.output['gcd_story'][0])

    def test_unlinked_before_first_batch(self):
        """Check the dictionary even when the last private link is gone."""
        self.assert_stopped("INSERT INTO taggit_tag VALUES (3, 'new', 'new')")
        self.db.execute('DELETE FROM taggit_taggeditem WHERE id = 9')
        self.assert_stopped('DELETE FROM taggit_taggeditem')

    def test_tag_approval_scope(self):
        """Require the exact reviewed ID, spelling and slug, not a count."""
        approved = {sha256(b'[3,"term","slug"]').hexdigest()}
        for row in [(4, 'term', 'slug'), (3, 'Term', 'slug'),
                    (3, 'term', 'changed')]:
            with self.subTest(row=row):
                self.db.execute('INSERT INTO taggit_tag VALUES (?, ?, ?)', row)
                with self.assertRaisesRegex(SelectionError, 'unlinked'):
                    read_catalog(self.db.cursor(), self.collect,
                                 batch_size=1, reviewed_tags=approved)
                self.assertFalse(self.output)
                self.db.execute('DELETE FROM taggit_tag WHERE id = ?', row[:1])

    def test_review_never_approves_private_use(self):
        """An approved unused term must still pass the private-use check."""
        self.db.execute('DELETE FROM taggit_taggeditem WHERE id != 9')
        approved = {sha256(b'[1,"shared","shared"]').hexdigest()}
        with self.assertRaisesRegex(SelectionError, 'private-only'):
            read_catalog(self.db.cursor(), self.collect,
                         batch_size=1, reviewed_tags=approved)
        self.assertFalse(self.output)

    def test_review_required_before_first_batch(self):
        """Do not guess when shared terms or generic targets are ambiguous."""
        for sql in [
            # A dangling or deleted GCD target cannot establish that a
            # keyword on a private collection is also in public use.
            'DELETE FROM taggit_taggeditem WHERE id = 10',
            'UPDATE gcd_story SET deleted = 1',
            """INSERT INTO taggit_taggeditem VALUES (6, 3, 1, 84)""",
            """INSERT INTO taggit_taggeditem VALUES (6, 1, 1, 4)""",
            """INSERT INTO taggit_taggeditem VALUES (6, 1, 1, 999)""",
            """UPDATE gcd_received_award SET content_type_id = 84
               WHERE id = 1""",
            """UPDATE gcd_received_award SET object_id = NULL
               WHERE id = 1""",
            """UPDATE django_content_type SET model = 'unreviewed'
               WHERE id = 9""",
        ]:
            self.assert_stopped(sql)

    def test_exact_type_names(self):
        """A case-insensitive comparison must not widen the approved map."""
        self.db.executescript("""
            ALTER TABLE django_content_type RENAME TO old_types;
            CREATE TABLE django_content_type (
                id, app_label TEXT COLLATE NOCASE, model TEXT COLLATE NOCASE
            );
            INSERT INTO django_content_type SELECT * FROM old_types;
        """)
        self.assert_stopped(
            "UPDATE django_content_type SET model = 'Story' WHERE id = 9"
        )

    def test_publisher_sort_name_is_source_only(self):
        """Keep December rows and values identical after migration 0078."""
        self.db.execute(
            'INSERT INTO gcd_publisher (id, name, deleted) '
            "VALUES (1, 'The Publisher', 0), (2, 'Hidden', 1)"
        )
        counts = read_catalog(self.db.cursor(), self.collect, batch_size=1)
        (original,) = self.output['gcd_publisher']
        self.assertEqual(original[:2], (1, 'The Publisher'))
        self.output.clear()
        self.db.executescript("""
            ALTER TABLE gcd_publisher ADD COLUMN sort_name
                varchar(255) NOT NULL DEFAULT '';
            UPDATE gcd_publisher SET sort_name = 'Publisher, The';
            INSERT INTO information_schema.columns VALUES
                ('fixture', 'gcd_publisher', 21, 'sort_name',
                 'varchar(255)', 'NO', 'MUL', '');
        """)
        self.assertEqual(
            read_catalog(self.db.cursor(), self.collect, batch_size=1), counts
        )
        self.assertEqual(self.output['gcd_publisher'], [original])

    def test_publisher_sort_name_drift(self):
        """Reject any other trailing field or definition before output."""
        self.db.execute("""
            INSERT INTO information_schema.columns VALUES
                ('fixture', 'gcd_publisher', 21, 'sort_name',
                 'varchar(255)', 'NO', 'MUL', '')
        """)
        for change in [
            "column_name='private_note'",
            "column_type='varchar(254)'",
            "is_nullable='YES'",
            "column_key=''",
            "column_key='UNI'",
            "extra='auto_increment'",
            "extra='VIRTUAL GENERATED'",
        ]:
            self.assert_stopped(
                f'UPDATE information_schema.columns SET {change} '
                "WHERE table_name='gcd_publisher' AND ordinal_position=21"
            )
        self.assert_stopped("""
            UPDATE information_schema.columns
            SET ordinal_position = CASE ordinal_position
                WHEN 20 THEN 21 ELSE 20 END
            WHERE table_name='gcd_publisher' AND ordinal_position IN (20, 21)
        """)
        self.assert_stopped("""
            INSERT INTO information_schema.columns VALUES
                ('fixture', 'gcd_publisher', 22, 'private_note',
                 'varchar(255)', 'NO', 'MUL', '')
        """)

    def test_schema_drift(self):
        """Reject extra, missing, retyped or differently keyed fields."""
        for sql in [
            """INSERT INTO information_schema.columns VALUES
               ('fixture', 'gcd_publisher', 999, 'sort_name',
                'varchar(255)', 'NO', '', '')""",
            "DELETE FROM information_schema.columns WHERE column_name='bio'",
            "UPDATE information_schema.columns SET column_type='bigint'",
            "UPDATE information_schema.columns SET column_key=''",
            "UPDATE information_schema.columns SET extra='VIRTUAL GENERATED'",
            "UPDATE information_schema.tables SET engine='MyISAM'",
        ]:
            self.assert_stopped(sql)

    def assert_stopped(self, sql):
        """Require preflight to reject the whole run, not just one row."""
        with self.subTest(sql=sql):
            self.output.clear()
            self.db.execute('SAVEPOINT check_rule')
            try:
                self.db.execute(sql)
                with self.assertRaises(SelectionError):
                    read_catalog(self.db.cursor(), self.collect, batch_size=1)
                self.assertFalse(self.output.keys())
            finally:
                self.db.execute('ROLLBACK TO check_rule')
                self.db.execute('RELEASE check_rule')

    def test_invalid_batch_size(self):
        """Never turn a negative or zero size into an unbounded read."""
        for size in [0, -1, True]:
            with self.assertRaises(ValueError):
                read_catalog(self.db.cursor(), self.collect, batch_size=size)

    def test_all_active_tables_and_batches(self):
        """A larger batch must not expose deleted rows or change key order."""
        active = {t.name for t in TABLES if t.rule == 'active'}
        for name in active:
            self.db.execute(
                f'INSERT INTO `{name}` (id, deleted) VALUES '
                '(104, 0), (103, 1), (101, 0), (102, 0)'
            )
        seen = {}

        def check(name, rows):
            self.assertLessEqual(len(rows), 2)
            if name in active:
                seen.setdefault(name, []).extend(
                    row[0] for row in rows if row[0] >= 100
                )

        read_catalog(self.db.cursor(), check, batch_size=2)
        self.assertEqual(seen, {name: [101, 102, 104] for name in active})

    def test_sink_failure_aborts(self):
        """Do not skip a failed batch or report a complete snapshot."""

        def fail(name, rows):
            self.assertEqual(name, 'django_content_type')
            raise OSError('sink unavailable')

        with self.assertRaisesRegex(OSError, 'sink unavailable'):
            read_catalog(self.db.cursor(), fail)
