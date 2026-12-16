"""Run two synthetic SQLite export weeks, without a live source or site."""

import argparse
import json
import os
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

from scripts.catalog_export.runner import RunFailure, run_once

# Only a floor for the small fixture, not a production sizing estimate.
MIN_FREE = 64 * 1024 * 1024
START = datetime(2026, 12, 1, 4, tzinfo=UTC)
ACTIONS = {
    'output': 'Choose a new writable path outside the checkout.',
    'disk': 'Check staging disk space. The fixture needs 64 MiB free.',
    'lab': 'Check mysqlclient, SQLite, local Docker and cached mysql:8.0.',
    'start': 'Inspect the disposable lab startup and Docker state.',
    'fixture': 'Inspect the isolated fixture setup and grants.',
    'selection': 'Inspect the private selection and its pinned receipts.',
    'build': 'Check the lock, source contract, disk space and staging files.',
    'verify': 'Check the staged ZIP against the fixture. Do not select it.',
    'switch': 'Outcome unknown. Inspect the selected revision before retry.',
    'cleanup': 'Check that the disposable MySQL container was removed.',
}


def check_lab():
    """Check local tools and the schema without connecting to a database."""
    from apps.stats.tests.catalog_mysql_lab import check_image
    from scripts.catalog_export.sqlite import declarations

    if sqlite3.sqlite_version_info < (3, 35):
        raise RuntimeError('SQLite RETURNING support is required')
    declarations()
    check_image()


def source_lab():
    """Never accept a database address, credentials or a settings module."""
    from apps.stats.tests.catalog_mysql_lab import mysql_lab

    return mysql_lab()


def _location(root):
    checkout = Path(__file__).resolve().parents[3]
    if (
        os.path.lexists(root)
        or root.resolve().is_relative_to(checkout)
        or not root.parent.is_dir()
        or not os.access(root.parent, os.W_OK | os.X_OK)
    ):
        raise ValueError('Expected a fresh private destination')


def run_weeks(root, report, admin, options):
    """Simulate only elapsed weeks; use the actual snapshot and ZIP code."""
    from apps.stats.tests.catalog_mysql import _seed, verify_fixture
    from apps.stats.tests.catalog_mysql_lab import grant_reader
    from scripts.catalog_export import mysql
    from scripts.catalog_export.reader import TABLES
    from scripts.catalog_export.weekly import read_release, unpack_full

    expected = _seed(admin)
    grant_reader(admin)
    read = mysql.read_snapshot

    def verify(folder, counts):
        release = read_release(folder)
        if len(release['deltas']) != len(report['weeks']):
            raise ValueError('Expected full-only then one delta')
        with TemporaryDirectory(dir=root) as temp:
            db = Path(temp) / 'check.db'
            unpack_full(folder, release, db)
            verify_fixture(db, counts, expected)

    def build(at):
        def dated(send, *, on_snapshot, **kwargs):
            return read(send, on_snapshot=lambda _: on_snapshot(at), **kwargs)

        with patch.object(mysql, 'read_snapshot', dated):
            result = run_once(root, as_of=at, source=options, verify=verify)
        report['weeks'].append(result)

    build(START)
    with admin.cursor() as cursor:
        cursor.execute("UPDATE gcd_story SET title='After' WHERE id=1")
        if cursor.rowcount != 1:
            raise ValueError('Missing synthetic Story')
    story = next(table for table in TABLES if table.name == 'gcd_story')
    row = list(expected['gcd_story'][0])
    row[[column.name for column in story.columns].index('title')] = 'After'
    expected['gcd_story'][0] = tuple(row)
    build(START + timedelta(weeks=1))


def exercise(root, report):
    """Start the disposable source, then require its cleanup to finish."""
    with source_lab() as (admin, options):
        try:
            run_weeks(root, report, admin, options)
        except RunFailure:
            raise
        except (Exception, KeyboardInterrupt) as error:
            raise RunFailure('fixture') from error
        finally:
            report['stage'] = 'cleanup'


def main(argv=None):
    """Emit a single sanitized result for the operator."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='New private directory')
    parser.add_argument(
        '--check-only',
        action='store_true',
        help='Check prerequisites without creating a lab',
    )
    args = parser.parse_args(argv)
    start = monotonic()
    report = {
        'run_id': uuid4().hex,
        'mode': 'synthetic',
        'simulated_dates': True,
        'status': 'failed',
        'stage': 'output',
        'weeks': [],
    }
    code = 1
    try:
        root = args.output
        _location(root)
        report['stage'] = 'disk'
        if shutil.disk_usage(root.parent).free < MIN_FREE:
            raise RunFailure('disk')
        report['stage'] = 'lab'
        check_lab()
        if args.check_only:
            report.update(stage='preflight', status='ready')
        else:
            report['stage'] = 'output'
            root.mkdir(mode=0o700)
            report['stage'] = 'start'
            exercise(root, report)
            report.update(stage='complete', status='passed')
        code = 0
    except RunFailure as failure:
        report['stage'] = failure.stage
        if isinstance(failure.__cause__, KeyboardInterrupt):
            code = 130
    except KeyboardInterrupt:
        code = 130
    except Exception:
        # Never emit driver, SQL or fixture details to operator logs.
        pass
    if code:
        report['next_action'] = ACTIONS[report['stage']]
    report['elapsed_seconds'] = round(monotonic() - start, 3)
    print(json.dumps(report))
    return code


if __name__ == '__main__':
    raise SystemExit(main())
