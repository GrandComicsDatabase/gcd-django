"""Exercise the private one-shot export and its operator report offline."""

import io
import json
import os
import unittest
from contextlib import contextmanager, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from apps.stats.tests import catalog_rehearsal as cli
from apps.stats.tests.test_catalog_weekly import START, WEEK, WeeklyFixture
from scripts.catalog_export.recovery import selected
from scripts.catalog_export.runner import RunFailure, run_once


class RunnerTests(WeeklyFixture):
    """Use the real weekly writer and selector with a tiny source."""

    def run_week(self, n, verify):
        """Observe a new week in the fixture's read-only snapshot."""
        self.at = START + n * WEEK
        self.value = str(n)
        return run_once(self.root, as_of=self.at, source={}, verify=verify)

    def test_staging_before_selection(self):
        """Parity must succeed before changing the selected snapshot."""
        seen = []

        def check(folder, counts):
            self.assertEqual(sum(counts.values()), 1)
            current = selected(self.root, now=self.at)
            seen.append(current.revision if current else 0)
            self.assertTrue((folder / 'current_sqlite.zip').is_file())

        first = self.run_week(0, check)
        second = self.run_week(1, check)
        self.assertEqual(seen, [0, 1])
        self.assertEqual(first['deltas'], 0)
        self.assertEqual(second['deltas'], 1)
        self.assertGreater(second['delta_bytes'], 0)
        self.assertEqual(second['revision'], 2)
        self.assertEqual(second['rows'], 1)
        self.assertEqual(second['tables'], 79)
        self.assertEqual(self.source.call_count, 2)

    def test_read_clock_follows_start(self):
        """Do not mistake the start of the command for publication."""
        self.at = START
        self.value = 'new'
        with (
            patch('scripts.catalog_export.runner.datetime') as command,
            patch(
                'scripts.catalog_export.weekly.datetime', wraps=type(START)
            ) as weekly,
        ):
            command.now.side_effect = [START - WEEK, START + WEEK]
            weekly.now.return_value = START + WEEK
            report = run_once(self.root, as_of=None, source={}, verify=Mock())
        self.assertEqual(report['snapshot_at'], '2026-12-01T04:00:00Z')
        result = selected(self.root, now=START + WEEK)
        self.assertEqual(
            result.release['published_at'], '2026-12-08T04:00:00Z'
        )

    def test_failed_parity_does_not_select(self):
        """Do not activate an unverified candidate or expose its values."""
        self.run_week(0, Mock())
        with self.assertRaises(RunFailure) as caught:
            self.run_week(1, Mock(side_effect=AssertionError('PRIVATE')))
        self.assertEqual(caught.exception.stage, 'verify')
        self.assertNotIn('PRIVATE', str(caught.exception))
        self.assertEqual(selected(self.root, now=self.at).revision, 1)
        self.assertTrue((self.root / '2026-12-08').is_dir())

    def test_lost_acknowledgment_is_not_retried(self):
        """Never assume a failed call means the switch did not happen."""
        replace = os.replace

        def stop(*args):
            replace(*args)
            raise OSError('interrupted')

        with patch('os.replace', stop), self.assertRaises(RunFailure) as error:
            self.run_week(0, Mock())
        self.assertEqual(error.exception.stage, 'switch')
        self.assertEqual(selected(self.root, now=self.at).revision, 1)
        self.assertEqual(self.source.call_count, 1)

    def test_reject_incomplete_prior_before_read(self):
        """Existing corrupt selection metadata is never a new baseline."""
        (self.root / '.sqlite-selection.json').write_text('null')
        with self.assertRaises(RunFailure) as error:
            self.run_week(0, Mock())
        self.assertEqual(error.exception.stage, 'selection')
        self.source.assert_not_called()


class CommandTests(unittest.TestCase):
    """Check dry-run boundaries without starting Docker."""

    def setUp(self):
        """Use a nonexistent destination under a private parent."""
        self.root = Path(self.enterContext(TemporaryDirectory())) / 'example'

    def command(self, *args):
        """Parse the single report, including failure cases."""
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = cli.main([str(self.root), *args])
        return code, json.loads(stdout.getvalue())

    def test_check_only(self):
        """Readiness must not create a directory or start a database."""
        with (
            patch.object(cli, 'check_lab') as check,
            patch.object(cli, 'exercise') as launch,
        ):
            code, report = self.command('--check-only')
        self.assertEqual(code, 0)
        self.assertEqual(report['status'], 'ready')
        self.assertFalse(self.root.exists())
        check.assert_called_once()
        launch.assert_not_called()

    def test_existing_directory_and_symlink(self):
        """Never reuse a selection or follow a dangling destination."""
        with patch.object(cli, 'check_lab') as check:
            self.root.mkdir()
            original = self.root
            (original / 'keep').write_text('keep')
            self.assertEqual(self.command()[0], 1)
            self.root = original.parent / 'link'
            self.root.symlink_to(original.parent / 'missing')
            self.assertEqual(self.command()[0], 1)
            self.assertTrue(self.root.is_symlink())
            self.assertEqual((original / 'keep').read_text(), 'keep')
        check.assert_not_called()

    def test_disk_floor(self):
        """Refuse insufficient space before attempting setup."""
        with (
            patch('shutil.disk_usage', return_value=Mock(free=0)),
            patch.object(cli, 'check_lab') as check,
        ):
            code, report = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(report['stage'], 'disk')
        self.assertFalse(self.root.exists())
        check.assert_not_called()

    def test_readiness_error(self):
        """A missing driver or image must not print command details."""
        with patch.object(
            cli, 'check_lab', side_effect=RuntimeError('SECRET')
        ):
            code, report = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(report['stage'], 'lab')
        self.assertTrue(report['next_action'])
        self.assertNotIn('SECRET', json.dumps(report))
        self.assertFalse(self.root.exists())

    def test_cleanup_failure(self):
        """Do not report success until the lab confirms shutdown."""

        @contextmanager
        def fail_on_exit():
            yield Mock(), {}
            raise RuntimeError('SECRET')

        with (
            patch.object(cli, 'check_lab'),
            patch.object(cli, 'source_lab', fail_on_exit),
            patch.object(cli, 'run_weeks'),
        ):
            code, report = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(report['stage'], 'cleanup')
        self.assertNotIn('SECRET', json.dumps(report))
        self.assertTrue(self.root.is_dir())
        self.assertEqual(self.root.stat().st_mode & 0o077, 0)

    def test_interrupted_switch(self):
        """Preserve the uncertain step and interrupted exit status."""

        def stop(*args, **kwargs):
            raise RunFailure('switch') from KeyboardInterrupt

        with (
            patch.object(cli, 'check_lab'),
            patch.object(cli, 'exercise', side_effect=stop),
        ):
            code, report = self.command()
        self.assertEqual(code, 130)
        self.assertIn('unknown', report['next_action'])
        self.assertEqual(report['stage'], 'switch')

    def test_switch_error_report(self):
        """The operator must inspect the pointer before doing anything."""
        with (
            patch.object(cli, 'check_lab'),
            patch.object(cli, 'exercise', side_effect=RunFailure('switch')),
        ):
            code, report = self.command()
        self.assertEqual(code, 1)
        self.assertEqual(report['stage'], 'switch')
        self.assertIn('unknown', report['next_action'])
        self.assertEqual(report['status'], 'failed')
