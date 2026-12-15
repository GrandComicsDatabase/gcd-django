"""Offline regression tests for the SQLite delta rehearsal."""

import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from hashlib import file_digest
from io import StringIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from apps.stats.tests.sqlite_delta import (
    apply_delta,
    build_delta,
    main,
    plan_updates,
)
from apps.stats.tests.sqlite_parity import compare


class DeltaTests(unittest.TestCase):
    """Exercise closed snapshots without touching the download service."""

    def setUp(self):
        """Include a non-id key, a missing parent and untyped values."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.base = self.root / 'base.db'
        self.target = self.root / 'target.db'
        self.patch = self.root / 'patch.zip'
        self.output = self.root / 'result.db'
        with closing(sqlite3.connect(self.base)) as db:
            db.executescript("""
                CREATE TABLE story (id INTEGER PRIMARY KEY, notes TEXT);
                CREATE TABLE link (
                    name TEXT UNIQUE,
                    story_ptr_id INTEGER PRIMARY KEY REFERENCES story(id),
                    value
                );
                CREATE INDEX by_value ON link(value);
                INSERT INTO story VALUES (1, ''), (2, NULL), (3, 'old');
                INSERT INTO link VALUES
                    ('one', 1, 1), ('two', 2, NULL), ('orphan', 8, 0);
            """)
        shutil.copyfile(self.base, self.target)
        with closing(sqlite3.connect(self.target)) as db:
            db.executescript("""
                DELETE FROM story WHERE id = 3;
                UPDATE story SET notes = NULL WHERE id = 1;
                INSERT INTO story VALUES (4, 'Astérix');
                DELETE FROM link WHERE story_ptr_id IN (1, 2);
                INSERT INTO link VALUES
                    ('two', 1, 1), ('one', 2, ''), ('new', 4, X'0001FF');
                UPDATE link SET value = 0.0 WHERE story_ptr_id = 8;
            """)

    def test_round_trip(self):
        """Check swaps, tombstones, type-only edits and unmodified inputs."""
        before = [p.read_bytes() for p in (self.base, self.target)]
        delta = build_delta(self.base, self.target, self.patch)
        self.assertEqual(
            (delta.inserted, delta.updated, delta.deleted), (2, 4, 1)
        )
        apply_delta(self.base, self.patch, self.output, delta.sha256)
        compare(self.target, self.output)
        self.assertEqual(
            before, [p.read_bytes() for p in (self.base, self.target)]
        )

    @patch('zipfile.ZIP64_LIMIT', 100)
    def test_large_changes(self):
        """A streamed patch can cross the ZIP32 limit after opening."""
        delta = build_delta(self.base, self.target, self.patch)
        apply_delta(self.base, self.patch, self.output, delta.sha256)
        compare(self.target, self.output)

    def test_identical(self):
        """A release with no row changes does not require a transfer."""
        delta = build_delta(self.base, self.base, self.patch)
        self.assertEqual(
            (delta.inserted, delta.updated, delta.deleted), (0, 0, 0)
        )
        self.assertEqual(plan_updates(delta.base, delta.target, [delta]), [])

    def test_bandwidth_baseline(self):
        """Only report savings for the ZIP of the exact target."""
        for snapshot in (self.target, self.base):
            with self.subTest(snapshot=snapshot.name):
                archive = snapshot.with_suffix('.zip')
                with ZipFile(archive, 'x', ZIP_DEFLATED, compresslevel=1) as z:
                    z.write(snapshot, 'release.db')
                output = self.root / snapshot.stem
                args = [
                    'sqlite_delta',
                    str(self.base),
                    str(self.target),
                    str(output),
                    '--full-zip',
                    str(archive),
                ]
                log = StringIO()
                with patch('sys.argv', args), redirect_stdout(log):
                    if snapshot == self.target:
                        main()
                        saved = (
                            archive.stat().st_size
                            - (output / 'delta.zip').stat().st_size
                        )
                        self.assertIn(f'saved {saved:,} bytes', log.getvalue())
                    else:
                        with self.assertRaisesRegex(ValueError, 'Full ZIP'):
                            main()
                        self.assertNotIn('saved ', log.getvalue())

    def test_wrong_source_or_archive(self):
        """Refuse mismatched, reordered or corrupt input before activation."""
        delta = build_delta(self.base, self.target, self.patch)
        with self.assertRaisesRegex(ValueError, 'base'):
            apply_delta(self.target, self.patch, self.output, delta.sha256)
        with self.patch.open('ab') as stream:
            stream.write(b'corruption')
        with self.assertRaisesRegex(ValueError, 'checksum'):
            apply_delta(self.base, self.patch, self.output, delta.sha256)
        self.assertFalse(self.output.exists())

    def test_incomplete_patch(self):
        """Even a correctly checksummed patch must reach its target."""
        build_delta(self.base, self.target, self.patch)
        broken = self.root / 'incomplete.zip'
        with ZipFile(self.patch) as good, ZipFile(broken, 'x') as bad:
            bad.writestr('manifest.json', good.read('manifest.json'))
            bad.writestr('changes.jsonl', b'')
        with broken.open('rb') as stream:
            digest = file_digest(stream, 'sha256').hexdigest()
        with self.assertRaisesRegex(ValueError, 'target'):
            apply_delta(self.base, broken, self.output, digest)
        self.assertFalse(self.output.exists())

    def test_schema_drift(self):
        """Never silently drop a column or ignore an index change."""
        with closing(sqlite3.connect(self.target)) as db:
            db.execute('DROP INDEX by_value')
        with self.assertRaisesRegex(ValueError, 'schema'):
            build_delta(self.base, self.target, self.patch)
        self.assertFalse(self.patch.exists())

    def test_preserve_existing_files(self):
        """Never overwrite a snapshot or accept a live database."""
        delta = build_delta(self.base, self.target, self.patch)
        with self.assertRaises(FileExistsError):
            build_delta(self.base, self.target, self.patch)
        with self.assertRaises(FileExistsError):
            apply_delta(self.base, self.patch, self.target, delta.sha256)
        self.output.with_suffix('.db-wal').touch()
        with self.assertRaises(FileExistsError):
            apply_delta(self.base, self.patch, self.output, delta.sha256)
        self.base.with_suffix('.db-shm').touch()
        with self.assertRaisesRegex(ValueError, 'sidecar'):
            apply_delta(
                self.base, self.patch, self.root / 'other.db', delta.sha256
            )

    def test_missed_weeks(self):
        """Chain eight logical versions and reject gaps or older bases."""
        history = []
        previous = self.base
        for week in range(9):
            new = self.root / f'{week}.db'
            shutil.copyfile(previous, new)
            with closing(sqlite3.connect(new)) as db:
                db.executescript(f"""
                    PRAGMA page_size = {4096 if week % 2 else 8192};
                    VACUUM;
                    INSERT INTO story VALUES ({week + 10}, 'changed');
                """)
            history.append(
                build_delta(previous, new, self.root / f'{week}.zip')
            )
            previous = new
        current = history[-1].target
        start = history[0].target
        self.assertIsNone(plan_updates(history[0].base, current, history))
        self.assertIsNone(plan_updates(start, current, history[2:]))
        gap = history[:4] + history[5:]
        self.assertIsNone(plan_updates(start, current, gap))
        chain = plan_updates(start, current, history)
        self.assertEqual(chain, history[1:])
        installed = self.root / '0.db'
        for week, link in enumerate(chain, 1):
            result = self.root / f'updated-{week}.db'
            apply_delta(
                installed, self.root / f'{week}.zip', result, link.sha256
            )
            installed = result
        compare(previous, installed)
