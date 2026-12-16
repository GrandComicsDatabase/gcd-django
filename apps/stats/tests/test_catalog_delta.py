"""Pin the SQLite v1 codec independently of ZIP timestamps and layout."""

import sqlite3
import unittest
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from scripts.catalog_export import delta

SCHEMA = 'a641a06a273f12fbbdbeb7415fd049b9110f98f810170b23218f849d800c3b57'
BASE = 'a3721b2f3d685c68fa6c37cb04fa7489f357cd5021b35beb562e824e663c23e6'
TARGET = '37b1f3b6f735603b24e95d1f82b27b2c1728cd5cec41aec14b5bc60c61312cc0'
MANIFEST = (
    '{"version":1,"schema":"'
    + SCHEMA
    + '","base":"'
    + BASE
    + '","target":"'
    + TARGET
    + '"}'
).encode()
CHANGES = (
    '["link",1,[7.0,1]]\n'
    '["link",2,null]\n'
    '["link",3,["É\\n",3]]\n'
    '["link",4,[{"hex":"00ff"},4]]\n'
    '["link",5,[null,5]]\n'
).encode()


class DeltaCodecTests(unittest.TestCase):
    """Verify output and reject malformed but correctly checksummed input."""

    def setUp(self):
        """Create the two vector endpoints from SQL, not codec output."""
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.base = self.root / 'base.db'
        self.target = self.root / 'target.db'
        self.patch = self.root / 'delta.zip'
        self.out = self.root / 'rebuilt.db'
        for path, values in [
            (self.base, "(7,1),('gone',2)"),
            (self.target, "(7.0,1),('É' || char(10),3),(x'00ff',4),(NULL,5)"),
        ]:
            with closing(sqlite3.connect(path)) as db:
                db.executescript(f"""
                    CREATE TABLE link (
                        value, story_ptr_id INTEGER PRIMARY KEY
                    );
                    INSERT INTO link VALUES {values};
                """)

    def test_vectors(self):
        """Check exact schema, typed contents, compact manifest and UTF-8."""
        self.assertEqual(delta.identity(self.base), (SCHEMA, BASE))
        self.assertEqual(delta.identity(self.target), (SCHEMA, TARGET))
        result = delta.build_delta(self.base, self.target, self.patch)
        self.assertEqual((result.base, result.target), (BASE, TARGET))
        with ZipFile(self.patch) as z:
            self.assertEqual(z.read('manifest.json'), MANIFEST)
            self.assertEqual(z.read('changes.jsonl'), CHANGES)
        delta.apply_delta(self.base, self.patch, self.out, result.sha256)
        self.assertEqual(delta.identity(self.out), (SCHEMA, TARGET))

    def reject(self, changes=CHANGES, manifest=MANIFEST, extra=None):
        """Exercise validation past the transport checksum."""
        with ZipFile(self.patch, 'w', ZIP_DEFLATED) as z:
            z.writestr('manifest.json', manifest)
            z.writestr('changes.jsonl', changes)
            if extra:
                z.writestr(extra, b'')
        checksum = sha256(self.patch.read_bytes()).hexdigest()
        with self.assertRaises(ValueError):
            delta.apply_delta(self.base, self.patch, self.out, checksum)
        self.assertFalse(self.out.exists())

    def test_member_and_manifest_validation(self):
        """Fail on extra files, ambiguous metadata or incompatible tags."""
        self.reject(extra='../unexpected')
        for change in (
            b'"version":1,"version":1',
            b'"version":true',
            b'"version":1.0',
            b'"version":2',
            b'"version":1,"extra":null',
        ):
            with self.subTest(change=change):
                self.reject(manifest=MANIFEST.replace(b'"version":1', change))
        self.reject(manifest=b'[]')
        self.reject(manifest=b' ' * 4096 + MANIFEST)

    def test_manifest_without_database(self):
        """Check retained metadata without replaying the changes."""
        delta.build_delta(self.base, self.target, self.patch)
        with ZipFile(self.patch) as archive:
            self.assertEqual(
                delta.read_manifest(archive),
                dict(version=1, schema=SCHEMA, base=BASE, target=TARGET),
            )
        for field in (SCHEMA, BASE, TARGET):
            with self.subTest(field=field):
                with ZipFile(self.patch, 'w') as archive:
                    archive.writestr('changes.jsonl', CHANGES)
                    archive.writestr(
                        'manifest.json',
                        MANIFEST.replace(field.encode(), b'G' * 64),
                    )
                with ZipFile(self.patch) as archive:
                    with self.assertRaises(ValueError):
                        delta.read_manifest(archive)

    def test_duplicate_and_reordered_changes(self):
        """Duplicate tombstones may otherwise replay to the correct target."""
        first, deleted, *rest = CHANGES.splitlines(keepends=True)
        self.reject(first + deleted + deleted + b''.join(rest))
        self.reject(deleted + first + b''.join(rest))
        self.reject(CHANGES + b'["link",6,null]\n')
        self.reject(CHANGES.rstrip())
        self.reject(CHANGES.replace(b'00ff', b'00FF'))

    def test_invalid_records(self):
        """Do not allow implicit coercions or arbitrary JSON structures."""
        for record in (
            b'[]',
            b'["unknown",1,null]',
            b'["link",true,[7.0,1]]',
            b'["link",1,[7.0,true]]',
            b'["link",1,[7.0,1.0]]',
            b'["link",1,[7.0,2]]',
            b'["link",1,[7.0]]',
            b'["link",1,[7.0,1,null]]',
            b'["link",1,[{"hex":1},1]]',
            b'["link",1,[true,1]]',
            b'["link",1,[[7],1]]',
            b'["link",1,[9223372036854775808,1]]',
            b'["link",1,[NaN,1]]',
            b'["link",1,[1e999,1]]',
            b'["link",1, [7.0,1]]',
            b'["link",1,["\xff",1]]',
        ):
            with self.subTest(record=record):
                self.reject(record + b'\n' + CHANGES.partition(b'\n')[2])

    def test_stream_limit(self):
        """The limit applies to the whole stream, not just each record."""
        with patch.object(delta, 'MAX_STREAM', len(CHANGES) - 1):
            with self.assertRaises(ValueError):
                delta.build_delta(self.base, self.target, self.patch)
            self.assertFalse(self.patch.exists())
            self.reject()

    def test_coercion(self):
        """Reject a number even if column affinity converts it to text."""
        for path, value in [(self.base, 'old'), (self.target, '7')]:
            with closing(sqlite3.connect(path)) as db:
                db.executescript(f"""
                    CREATE TABLE textrow (id INTEGER PRIMARY KEY, v TEXT);
                    INSERT INTO textrow VALUES (6, '{value}');
                """)
        delta.build_delta(self.base, self.target, self.patch)
        with ZipFile(self.patch) as archive:
            manifest = archive.read('manifest.json')
        self.reject(CHANGES + b'["textrow",6,[6,7]]\n', manifest)

    def test_line_limit(self):
        """Reject oversized records both when building and when applying."""
        with patch.object(delta, 'MAX_LINE', 16):
            with self.assertRaises(ValueError):
                delta.build_delta(self.base, self.target, self.patch)
            self.assertFalse(self.patch.exists())
            self.reject()
